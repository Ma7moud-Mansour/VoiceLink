import hashlib
import math
import os
import socket
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from voice_protocol import *
from relay import serve_pair


def tone():
    period = struct.pack("<80h",*[round(6000*math.sin(i*math.tau/80)) for i in range(80)])
    return make_wav(period*12000)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.key=os.urandom(32)
        self.sid=os.urandom(16)
        self.a=Session(self.key,self.sid,b"A")
        self.b=Session(self.key,self.sid,b"B")
        self.mid=os.urandom(16)
        self.wav=make_wav(bytes(320))
        self.record=self.a.seal(b"V",self.mid,self.wav)[0]

    def test_wav_round_trip(self):
        self.assertEqual(self.b.open(self.record)[2],self.wav)

    def test_independent_encryption(self):
        other=Session(self.key,self.sid,b"A").seal(b"V",self.mid,self.wav)[0]
        self.assertNotEqual(self.record[HEADER.size:],other[HEADER.size:])

    def test_wrong_key(self):
        with self.assertRaisesRegex(ValueError,"Integrity"):
            Session(os.urandom(32),self.sid,b"B").open(self.record)

    def test_invalid_authentication(self):
        with self.assertRaisesRegex(ValueError,"Integrity"):
            self.b.open(self.record[:-1]+bytes([self.record[-1]^1]))
        self.assertEqual(self.b.received,0)

    def test_inner_layer_integrity(self):
        subkeys=keys(self.key,self.sid,b"A",b"V")
        header=self.record[:HEADER.size]
        body=SecretBox(subkeys[2]).decrypt(self.record[HEADER.size:])
        for i in (1,0):
            with self.subTest(layer=i):
                cipher=(AESGCM if i==0 else ChaCha20Poly1305)(subkeys[i])
                altered=body[:-1]+bytes([body[-1]^1])
                with self.assertRaises(InvalidTag): cipher.decrypt(altered[:12],altered[12:],header)
                body=cipher.decrypt(body[:12],body[12:],header)

    def test_replay(self):
        self.b.open(self.record)
        with self.assertRaisesRegex(ValueError,"Duplicate"): self.b.open(self.record)

    def test_invalid_session_and_direction(self):
        for target in (self.a,Session(self.key,os.urandom(16),b"B")):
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
        with self.assertRaises(ValueError): self.b.open(b"VLC2"+self.record[4:])

    def test_three_stage_tcp(self):
        wav=tone()
        self.assertEqual(len(samples(wav)),1920000)
        with socket.create_server(("127.0.0.1",0)) as listener:
            log=[]
            def relay():
                left,_=listener.accept()
                right,_=listener.accept()
                serve_pair(left,right,log.append)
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
            self.assertGreaterEqual(len(log),7)


if __name__=="__main__":
    unittest.main()
