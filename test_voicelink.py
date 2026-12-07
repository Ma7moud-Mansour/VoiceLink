import hashlib
import math
import os
import queue
import socket
import struct
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from endpoint import Clip, EndpointConnection, discover_relay
from evidence import STAGES, combine, event, write_csv
from relay import accept_pair, serve_pair, start_discovery_responder
from voice_protocol import (
    GCM_TAG_BYTES, HEADER, HELLO_BYTES, HMAC_BYTES, LAYERS, LIMIT, LIVE_BYTES, LIVE_END, LIVE_PCM,
    LIVE_START, MAGIC, NONCE_BYTES,
    OAEP, RECORD_OVERHEAD, RSA_BITS, RSA_BYTES, RSA_EXPONENT, Session,
    handshake, make_wav, read_frame, samples, send_frame,
)


def tone():
    period = struct.pack("<80h",*[round(6000*math.sin(i*math.tau/80)) for i in range(80)])
    return make_wav(period*12000)


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private_a = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
        cls.private_b = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)

    def setUp(self):
        self.key=os.urandom(32)
        self.sid=os.urandom(16)
        self.a = Session(self.key, self.sid, b"A", self.private_a, self.private_b.public_key())
        self.b = Session(self.key, self.sid, b"B", self.private_b, self.private_a.public_key())
        self.mid=os.urandom(16)
        self.wav=make_wav(bytes(320))
        self.record=self.a.seal(b"V",self.mid,self.wav)[0]

    def test_wav_round_trip(self):
        self.assertEqual(self.b.open(self.record)[2],self.wav)

    def test_live_record_validates_pcm_and_control_payloads(self):
        sequence = self.a.sent
        malformed = (b"", b"\xff", LIVE_START + b"x", LIVE_END + b"x", LIVE_PCM + bytes(LIVE_BYTES - 1))
        for payload in malformed:
            with self.subTest(phase=payload[:1], length=len(payload)):
                with self.assertRaisesRegex(ValueError, "Invalid live audio record"):
                    self.a.seal(b"L", self.mid, payload)
        self.assertEqual(self.a.sent, sequence)
        for payload in (LIVE_START, LIVE_PCM + bytes(LIVE_BYTES), LIVE_END):
            record, _ = self.a.seal(b"L", self.mid, payload)
            self.assertEqual(self.b.open(record)[:3], (b"L", self.mid, payload))

    def test_independent_encryption(self):
        other = replace(self.a, sent=0).seal(b"V", self.mid, self.wav)[0]
        start, end = HEADER.size, HEADER.size + RSA_BYTES
        key = self.private_b.decrypt(self.record[start:end], OAEP)
        other_key = self.private_b.decrypt(other[start:end], OAEP)
        self.assertEqual(len(key), 32)
        self.assertNotEqual(key, other_key)

    def test_wrong_key(self):
        with self.assertRaisesRegex(ValueError,"Integrity"):
            replace(self.b, master=os.urandom(32)).open(self.record)

    def test_invalid_authentication(self):
        private_key = Mock()
        receiver = replace(self.b, private_key=private_key)
        with self.assertRaisesRegex(ValueError, "Integrity"):
            receiver.open(self.record[:-1] + bytes([self.record[-1] ^ 1]))
        private_key.decrypt.assert_not_called()
        self.assertEqual(receiver.received, 0)

    def test_rsa_requires_the_recipient_private_key(self):
        receiver = replace(self.b, private_key=self.private_a)
        with self.assertRaisesRegex(ValueError, "Integrity"):
            receiver.open(self.record)
        self.assertEqual(receiver.received, 0)

    def test_aes_authenticates_the_record_header(self):
        start, end = HEADER.size, HEADER.size + RSA_BYTES
        header = self.record[:start]
        key = self.private_b.decrypt(self.record[start:end], OAEP)
        nonce, sealed = self.record[end:end + NONCE_BYTES], self.record[end + NONCE_BYTES:-HMAC_BYTES]
        self.assertEqual(AESGCM(key).decrypt(nonce, sealed, header), self.wav)
        with self.assertRaises(InvalidTag):
            AESGCM(key).decrypt(nonce, sealed, header[:-1])

    def test_layer_order_and_sizes(self):
        record, protection = self.a.seal(b"V", self.mid, self.wav)
        _, _, _, opening = self.b.open(record)
        deltas = (NONCE_BYTES + GCM_TAG_BYTES, RSA_BYTES, HMAC_BYTES)
        self.assertEqual(len(record), len(self.wav) + RECORD_OVERHEAD)
        self.assertEqual([(name, after - before) for name, before, after, _ in protection],
                         list(zip(LAYERS, deltas, strict=True)))
        self.assertEqual([(name, before - after) for name, before, after, _ in opening],
                         list(zip(reversed(LAYERS), reversed(deltas), strict=True)))

    def test_handshake_rejects_mismatched_endpoint_keys(self):
        left, right = socket.socketpair()
        with left, right, ThreadPoolExecutor(2) as pool:
            left.settimeout(5)
            right.settimeout(5)
            pending = pool.submit(handshake, left, b"A", self.key)
            with self.assertRaisesRegex(ValueError, "greeting authentication failed"):
                handshake(right, b"B", os.urandom(32))
            with self.assertRaisesRegex(ValueError, "greeting authentication failed"):
                pending.result(timeout=5)

    def test_replay(self):
        self.b.open(self.record)
        with self.assertRaisesRegex(ValueError,"Duplicate"): self.b.open(self.record)

    def test_invalid_session_and_direction(self):
        for target in (self.a, replace(self.b, sid=os.urandom(16))):
            with self.assertRaises(ValueError): target.open(self.record)

    def test_empty_and_truncated_wav(self):
        with self.assertRaises(ValueError): make_wav(b"")
        with self.assertRaises(ValueError): samples(self.wav[:-4])

    def test_fragmented_and_coalesced(self):
        reader,writer=socket.socketpair()
        with reader,writer:
            for part in (b"\0",b"\0\0",b"\x03abc\0\0\0\x02de"): writer.sendall(part)
            self.assertEqual((read_frame(reader),read_frame(reader)),(b"abc",b"de"))

    def test_reject_size_and_partial(self):
        for data,error in [(struct.pack("!I",LIMIT+1),ValueError),(b"\x00\x00\x00\x05hi",EOFError)]:
            reader,writer=socket.socketpair()
            with reader,writer:
                writer.sendall(data)
                writer.shutdown(socket.SHUT_WR)
                with self.assertRaises(error): read_frame(reader)

    def test_unknown_version(self):
        with self.assertRaises(ValueError): self.b.open(b"VLC1"+self.record[4:])

    def test_three_stage_tcp(self):
        wav=tone()
        self.assertEqual(len(samples(wav)),1920000)
        with socket.create_server(("127.0.0.1",0)) as listener:
            log=[]
            def relay():
                serve_pair(*accept_pair(listener), observe=log.append)
            worker=threading.Thread(target=relay,daemon=True)
            worker.start()
            with socket.create_connection(listener.getsockname(),timeout=5) as left, socket.create_connection(listener.getsockname(),timeout=5) as right, ThreadPoolExecutor(2) as pool:
                future=pool.submit(handshake,left,b"A",self.key)
                b=handshake(right,b"B",self.key)
                a=future.result(timeout=5)
                self.assertEqual(a.sid,b.sid)
                for sender,receiver,src,dst in [(a,b,left,right),(b,a,right,left)]:
                    mid=os.urandom(16)
                    packet,_=sender.seal(b"V",mid,wav)
                    send_frame(src,packet)
                    kind,got,plain,_=receiver.open(read_frame(dst))
                    self.assertEqual((kind,got,hashlib.sha256(plain).digest()),(b"V",mid,hashlib.sha256(wav).digest()))
                    send_frame(dst,receiver.seal(b"K",got,b"verified")[0])
                    self.assertEqual(sender.open(read_frame(src))[:3],(b"K",mid,b"verified"))
                invalid=a.seal(b"V",os.urandom(16),wav)[0]
                send_frame(left,invalid[:-1]+bytes([invalid[-1]^1]))
                with self.assertRaisesRegex(ValueError,"Integrity"): b.open(read_frame(right))
            worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(log), 5)

    def test_relay_pairs_after_waiting_endpoint_disconnects(self):
        with socket.create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(3) as pool:
            address = listener.getsockname()
            pair = pool.submit(accept_pair, listener, 2)
            with socket.create_connection(address, timeout=2) as abandoned:
                greeting = b"B" + MAGIC
                send_frame(abandoned, greeting + os.urandom(HELLO_BYTES - len(greeting)))
            with socket.create_connection(address, timeout=3) as right, \
                    socket.create_connection(address, timeout=3) as left:
                a = pool.submit(handshake, left, b"A", self.key)
                b = pool.submit(handshake, right, b"B", self.key)
                relay_a, relay_b = pair.result(timeout=3)
                with relay_a, relay_b:
                    self.assertEqual(relay_a.getpeername(), left.getsockname())
                    self.assertEqual(relay_b.getpeername(), right.getsockname())
                    self.assertEqual(a.result(timeout=3).sid, b.result(timeout=3).sid)

    def test_evidence_counts_only_matching_complete_journeys(self):
        digest = hashlib.sha256(self.wav).hexdigest()
        rows = {"A": [], "M": [], "B": []}
        for stage, observer in zip(STAGES, ("A", "M", "B", "M", "A"), strict=True):
            rows[observer].append(event(self.sid, self.mid, "A", observer, stage,
                                        frame_bytes=500, wav_sha256=digest, ack_ms=12))
        rows["B"].append(event(self.sid, os.urandom(16), "B", "B", "voice sent"))
        with TemporaryDirectory() as folder:
            files = [Path(folder, f"{role}.csv") for role in rows]
            for path, role in zip(files, rows, strict=True):
                with path.open("w", newline="", encoding="utf-8") as output:
                    write_csv(output, rows[role])
            timeline, summary = Path(folder, "timeline.csv"), Path(folder, "summary.md")
            combine(files, timeline, summary)
            self.assertEqual(len(timeline.read_text(encoding="utf-8").splitlines()), 7)
            report = summary.read_text(encoding="utf-8")
            self.assertIn("A → M → B | 1 | 1 | 12.0 ms", report)
            self.assertIn("B → M → A | 1 | 0 |", report)

    def test_direct_p2p_connection_without_relay(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        events_a, events_b = queue.Queue(), queue.Queue()
        conn_a = EndpointConnection(("127.0.0.1", port), "A", self.key, events_a, discover_relay_enabled=False)
        conn_b = EndpointConnection(("127.0.0.1", port), "B", self.key, events_b, discover_relay_enabled=False)
        conn_b.start()
        conn_a.start()
        try:
            seen_a, seen_b = set(), set()
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and ("connected" not in seen_a or "connected" not in seen_b):
                for q, seen in ((events_a, seen_a), (events_b, seen_b)):
                    try:
                        _, kind, _ = q.get(timeout=0.05)
                        seen.add(kind)
                    except queue.Empty:
                        pass
            self.assertIn("connected", seen_a)
            self.assertIn("connected", seen_b)
            self.assertEqual(conn_a.transport_mode, "direct")
            self.assertEqual(conn_b.transport_mode, "direct")

            clip = Clip.from_wav(self.wav)
            conn_a.send(self.mid, clip)
            received_wav = None
            ack_seen = False
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and (received_wav is None or not ack_seen):
                try:
                    _, kind, data = events_b.get(timeout=0.05)
                    if kind == "received":
                        received_wav = data[1].wav
                except queue.Empty:
                    pass
                try:
                    _, kind, _ = events_a.get(timeout=0.05)
                    if kind == "ack":
                        ack_seen = True
                except queue.Empty:
                    pass
            self.assertEqual(received_wav, self.wav)
            self.assertTrue(ack_seen)
        finally:
            conn_a.disconnect()
            conn_b.disconnect()

    def test_lan_discovery_routes_endpoints_through_relay_without_relay_ip(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_probe:
            udp_probe.bind(("127.0.0.1", 0))
            disc_port = udp_probe.getsockname()[1]
        with socket.create_server(("0.0.0.0", 0)) as listener:
            tcp_port = listener.getsockname()[1]
            discovery = start_discovery_responder(tcp_port, bind_host="0.0.0.0", discovery_port=disc_port)
            self.assertIsNotNone(discovery)
            disc_stop, disc_sock, _ = discovery
            observed = []
            relay_stop = threading.Event()

            def run_relay():
                try:
                    pair = accept_pair(listener, pairing_timeout=6, stop=relay_stop)
                    serve_pair(*pair, observe=observed.append)
                except InterruptedError:
                    pass

            relay_thread = threading.Thread(target=run_relay, daemon=True)
            relay_thread.start()
            events_a, events_b = queue.Queue(), queue.Queue()
            # A and B enter dummy peer IPs (NOT M's IP); discovery should route both through M.
            conn_a = EndpointConnection(("192.0.2.20", tcp_port), "A", self.key, events_a, discovery_port=disc_port)
            conn_b = EndpointConnection(("192.0.2.10", tcp_port), "B", self.key, events_b, discovery_port=disc_port)
            try:
                found = discover_relay(tcp_port, peer_host="192.0.2.20", timeout=1.0, discovery_port=disc_port)
                self.assertIsNotNone(found)
                self.assertEqual(found[1], tcp_port)

                conn_a.start()
                conn_b.start()
                seen_a, seen_b = set(), set()
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and ("connected" not in seen_a or "connected" not in seen_b):
                    for q, seen in ((events_a, seen_a), (events_b, seen_b)):
                        try:
                            _, kind, _ = q.get(timeout=0.05)
                            seen.add(kind)
                        except queue.Empty:
                            pass
                self.assertIn("connected", seen_a)
                self.assertIn("connected", seen_b)
                self.assertEqual(conn_a.transport_mode, "relay")
                self.assertEqual(conn_b.transport_mode, "relay")

                conn_a.send(self.mid, Clip.from_wav(self.wav))
                ack_seen = False
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not ack_seen:
                    try:
                        _, kind, _ = events_a.get(timeout=0.05)
                        if kind == "ack":
                            ack_seen = True
                    except queue.Empty:
                        pass
                self.assertTrue(ack_seen)
                self.assertGreaterEqual(len(observed), 2)
            finally:
                conn_a.disconnect()
                conn_b.disconnect()
                relay_stop.set()
                disc_stop.set()
                disc_sock.close()
                relay_thread.join(3)


if __name__=="__main__":
    unittest.main()
