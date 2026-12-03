"""Repeatable local rehearsal using the production TCP relay and protocol."""
import math
import os
import socket
import struct
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from endpoint import RATE, Clip
from evidence import combine, event, write_csv
from relay import RelayFrame, accept_pair, serve_pair
from voice_protocol import (
    HEADER, LIVE_BYTES, LIVE_END, LIVE_PCM, LIVE_START, NONCE_BYTES, RSA_BYTES,
    handshake, make_wav, read_frame, send_frame,
)


def open_passive_demo():
    """Verify the bundled spoken fixture as its explicitly enrolled demo recipient."""
    fixture = Path(__file__).with_name("assets") / "passive_demo.wav"
    source = Clip.from_file(fixture)
    demo_key = os.urandom(32)
    mid = os.urandom(16)
    left, right = socket.socketpair()
    with left, right, ThreadPoolExecutor(max_workers=2) as workers:
        left.settimeout(5)
        right.settimeout(5)
        pending = workers.submit(handshake, left, b"A", demo_key)
        demo_listener = handshake(right, b"B", demo_key)
        sender = pending.result(timeout=5)
        record, _ = sender.seal(b"V", mid, source.wav)
        kind, received_id, wav, _ = demo_listener.open(record)
    if (kind, received_id, wav) != (b"V", mid, source.wav):
        raise RuntimeError("The verified demo audio did not match the spoken fixture.")
    return Clip.from_wav(wav)


@lru_cache(maxsize=2)
def synthetic_wav(role):
    """Make a 60-second signal with a different frequency for each endpoint."""
    frequency = 200 if role == "A" else 320
    envelope = (0, .08, .3, .7, .45, .12, .46, .96, .32, .18,
                .62, .5, .1, 0, .22, .8, .28, .56, .9, .2)
    block_size = RATE // 10
    pulse = [23_000 * math.sin(math.tau * frequency * i / RATE) for i in range(block_size)]
    dynamics = (0.18, 0.47, 0.21, 0.88, 0.63, 0.29, 0.56, 0.82, 0.11, 0.37,
                0.69, 0.96, 0.23, 0.43, 0.76, 0.40, 0.20, 0.62, 0.82, 0.50,
                0.12, 0.79, 0.51, 0.25, 0.91, 0.62, 0.28, 0.75, 0.40, 0.12)
    recording = bytearray()
    pack = struct.Struct(f"<{block_size}h").pack
    for gain in dynamics:
        for amplitude in envelope:
            level = gain * amplitude
            recording.extend(pack(*(round(level * sample) for sample in pulse)))
    return make_wav(recording)


@dataclass(frozen=True)
class Exchange:
    sender: str
    receiver: str
    digest: str
    wav_bytes: int
    record_bytes: int
    ack_ms: float


@dataclass(frozen=True)
class RelayIntegrity:
    original_digest: str
    forwarded_digest: str
    rejection: str
    recovered_bytes: int


@dataclass(frozen=True)
class LabResult:
    exchanges: tuple[Exchange, ...]
    frames: tuple[RelayFrame, ...]
    rows: dict
    wrong_key_reason: str
    relay_integrity: RelayIntegrity


def _receive_voice(receiver, source, conn, observations):
    packet = read_frame(conn)
    kind, mid, wav, _ = receiver.open(packet)
    if kind != b"V":
        raise RuntimeError("The rehearsal expected a voice record.")
    observations.append(event(receiver.sid, mid, source, receiver.role.decode(), "voice verified",
                              len(packet) + 4, sha256(wav).hexdigest()))
    send_frame(conn, receiver.seal(b"K", mid, b"verified")[0])
    return mid, wav


def _check_relay_integrity(sender, receiver):
    """Check rejection and recovery with generated PCM on two private links."""
    mid = os.urandom(16)
    first = LIVE_PCM + bytes(LIVE_BYTES)
    later = LIVE_PCM + b"\x00\x02" * (LIVE_BYTES // 2)

    source, relay_input = socket.socketpair()
    with source, relay_input:
        relay_output, target = socket.socketpair()
        with relay_output, target:
            for conn in (source, relay_input, relay_output, target):
                conn.settimeout(2)

            def verify_forwarded(payload):
                send_frame(source, sender.seal(b"L", mid, payload)[0])
                send_frame(relay_output, read_frame(relay_input))
                if receiver.open(read_frame(target))[:3] != (b"L", mid, payload):
                    raise RuntimeError("The authentic live record did not open at B.")

            verify_forwarded(LIVE_START)
            original, _ = sender.seal(b"L", mid, first)
            if replace(receiver).open(original)[:3] != (b"L", mid, first):
                raise RuntimeError("The unchanged rehearsal control did not open.")
            last_received = receiver.received
            send_frame(source, original)

            # M only sees the framed bytes of this locally generated fixture.
            forwarded = bytearray(read_frame(relay_input))
            forwarded[HEADER.size + RSA_BYTES + NONCE_BYTES] ^= 1
            send_frame(relay_output, bytes(forwarded))

            try:
                receiver.open(read_frame(target))
            except ValueError as error:
                if str(error) != "Integrity verification failed":
                    raise
                reason = str(error)
            else:
                raise RuntimeError("B unexpectedly accepted the record altered by M.")
            if receiver.received != last_received:
                raise RuntimeError("B advanced the receive sequence for the altered record.")
            verify_forwarded(later)
            verify_forwarded(LIVE_END)

    return RelayIntegrity(sha256(original).hexdigest(), sha256(forwarded).hexdigest(), reason, len(later) - 1)


def run_rehearsal(on_step=lambda _stage, _message: None, on_frame=None):
    rows = {role: [] for role in "AMB"}
    frames = []
    exchanges = []
    key = os.urandom(32)
    stop = threading.Event()
    lab_failure = []

    def observe(frame):
        frames.append(frame)
        if on_frame is not None:
            on_frame(frame)

    with socket.create_server(("127.0.0.1", 0)) as listener:
        address = listener.getsockname()

        def relay():
            try:
                peers = accept_pair(listener, stop=stop)
                serve_pair(*peers, observe=None, evidence=rows["M"].append, on_frame=observe)
            except InterruptedError:
                pass
            except OSError as error:
                lab_failure.append(error)

        worker = threading.Thread(target=relay, daemon=True)
        worker.start()
        try:
            on_step("relay", f"{address[0]}:{address[1]}")
            with (socket.create_connection(address, timeout=5) as left,
                  socket.create_connection(address, timeout=5) as right,
                  ThreadPoolExecutor(max_workers=2) as pool):
                waiting = pool.submit(handshake, left, b"A", key)
                b = handshake(right, b"B", key)
                a = waiting.result(timeout=5)
                if a.sid != b.sid:
                    raise RuntimeError("Endpoints did not agree on the rehearsal session.")
                on_step("paired", "A and B established the same session.")

                for sender, receiver, tx, rx in ((a, b, left, right), (b, a, right, left)):
                    source, target = sender.role.decode(), receiver.role.decode()
                    wav = synthetic_wav(source)
                    mid = os.urandom(16)
                    digest = sha256(wav).hexdigest()
                    started = time.monotonic()
                    record, _ = sender.seal(b"V", mid, wav)
                    send_frame(tx, record)
                    rows[source].append(event(a.sid, mid, source, source, "voice sent",
                                              len(record) + 4, digest))
                    seen, recovered = _receive_voice(receiver, source, rx, rows[target])
                    if (seen, recovered) != (mid, wav):
                        raise RuntimeError(f"Audio comparison failed at endpoint {target}.")
                    receipt = read_frame(tx)
                    if sender.open(receipt)[:3] != (b"K", mid, b"verified"):
                        raise RuntimeError(f"Endpoint {source} did not verify the receipt.")
                    elapsed = (time.monotonic() - started) * 1000
                    rows[source].append(event(a.sid, mid, source, source, "ack verified",
                                              len(receipt) + 4, ack_ms=elapsed))
                    exchanges.append(Exchange(source, target, digest, len(wav), len(record), elapsed))
                    on_step(source, f"{source} → M → {target}  ·  SHA-256 matched  ·  ACK {elapsed:.1f} ms")

                # Open the last real record in a separate receiver with an unrelated key.
                try:
                    replace(a, master=os.urandom(32), received=0).open(record)
                except ValueError as error:
                    if str(error) != "Integrity verification failed":
                        raise
                    reason = str(error)
                else:
                    raise RuntimeError("The wrong-key control unexpectedly opened a record.")
                on_step("integrity", "Integrity verification failed. The receiver produced no audio.")
                relay_integrity = _check_relay_integrity(a, b)
        finally:
            stop.set()
            worker.join(5)

    if lab_failure or worker.is_alive() or len(frames) != 4:
        raise RuntimeError("The relay did not record all four rehearsal frames.")
    return LabResult(tuple(exchanges), tuple(frames), rows, reason, relay_integrity)


def export_rehearsal(result, destination):
    destination = Path(destination)
    with TemporaryDirectory(prefix=".voicelink-", dir=destination.parent) as temp:
        work = Path(temp)
        sources = [work / f"{role}.csv" for role in "AMB"]
        for path, role in zip(sources, "AMB", strict=True):
            with path.open("w", newline="", encoding="utf-8") as output:
                write_csv(output, result.rows[role])
        timeline = work / "voice_journey.csv"
        summary = work / "voice_journey_summary.md"
        combine(sources, timeline, summary)
        with summary.open("a", encoding="utf-8") as output:
            integrity = result.relay_integrity
            output.write("\n### Local rehearsal\n\n"
                         "Both 60-second notes were synthetic and crossed a loopback relay.\n"
                         f"Wrong-key control: {result.wrong_key_reason}.\n"
                         "\n### Active MITM integrity check\n\n"
                         "In the isolated synthetic check, M changed the ciphertext after receiving it from A. "
                         "The unchanged control opened. B rejected the modified live record before releasing audio. "
                         "B then recovered the next authentic PCM block in the same stream.\n\n"
                         f"- Record from A (SHA-256): `{integrity.original_digest}`\n"
                         f"- Record forwarded by M (SHA-256): `{integrity.forwarded_digest}`\n"
                         f"- Receiver result: {integrity.rejection}.\n"
                         f"- Verified PCM after rejection: {integrity.recovered_bytes:,} bytes.\n")
        archive = work / "evidence.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
            for path in (*sources, timeline, summary):
                output.write(path, path.name)
        os.replace(archive, destination)
