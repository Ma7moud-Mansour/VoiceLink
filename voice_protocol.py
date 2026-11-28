"""VoiceLink v1. External protocol header is authenticated at both endpoints."""
import hashlib
import io
import os
import socket
import struct
import time
import wave
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from nacl.exceptions import CryptoError
from nacl.secret import SecretBox

LIMIT = 4 * 1024 * 1024
HEADER = struct.Struct("!4s16sccQ16s")
LAYERS = ("AES-256-GCM", "ChaCha20-Poly1305", "XSalsa20-Poly1305")


def exact(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(min(65536, size - len(result)))
        if not chunk:
            raise EOFError("Peer disconnected")
        result.extend(chunk)
    return bytes(result)


def read_frame(sock):
    size, = struct.unpack("!I", exact(sock, 4))
    if not 0 < size <= LIMIT:
        raise ValueError("Frame size outside allowed range")
    return exact(sock, size)


def send_frame(sock, payload):
    if not 0 < len(payload) <= LIMIT:
        raise ValueError("Frame size outside allowed range")
    sock.sendall(struct.pack("!I", len(payload)) + payload)


def make_wav(pcm):
    if not pcm or len(pcm) % 2:
        raise ValueError("Empty or partial audio sample")
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(pcm)
    return out.getvalue()


def samples(wav):
    try:
        with wave.open(io.BytesIO(wav), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
                raise ValueError("Use a mono 16 kHz 16-bit PCM WAV")
            frames = audio.getnframes()
            if not 0 < frames <= 16000 * 65:
                raise ValueError("Use a recording up to 65 seconds")
            pcm = audio.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError("Incomplete recording")
            return pcm
    except (wave.Error, EOFError) as error:
        raise ValueError("Invalid WAV") from error


def keys(master, session, direction, kind):
    if len(master) != 32:
        raise ValueError("Endpoint key must be 32 bytes")
    return [HKDF(algorithm=hashes.SHA256(), length=32, salt=session,
                 info=b"VoiceLink/1/" + direction + kind + bytes([i])).derive(master)
            for i in range(3)]


def cascade(payload, header, subkeys, decrypt=False):
    stats = []
    for i in (reversed(range(3)) if decrypt else range(3)):
        start = time.perf_counter_ns()
        before = len(payload)
        if i == 2:
            box = SecretBox(subkeys[i])
            payload = box.decrypt(payload) if decrypt else bytes(box.encrypt(payload))
        else:
            cipher = (AESGCM if i == 0 else ChaCha20Poly1305)(subkeys[i])
            if decrypt:
                payload = cipher.decrypt(payload[:12], payload[12:], header)
            else:
                nonce = os.urandom(12)
                payload = nonce + cipher.encrypt(nonce, payload, header)
        stats.append((LAYERS[i], before, len(payload), (time.perf_counter_ns()-start)/1e6))
    return payload, stats


@dataclass
class Session:
    master: bytes = field(repr=False)
    sid: bytes
    role: bytes
    sent: int = 0
    received: int = 0

    def seal(self, kind, msgid, payload):
        if kind not in (b"V", b"K") or len(msgid) != 16:
            raise ValueError("Invalid record")
        self.sent += 1
        header = HEADER.pack(b"VLC1", self.sid, self.role, kind, self.sent, msgid)
        body, stats = cascade(payload, header, keys(self.master, self.sid, self.role, kind))
        return header + body, stats

    def open(self, record):
        if len(record) < HEADER.size + 96:
            raise ValueError("Incomplete encrypted record")
        header = record[:HEADER.size]
        magic, sid, direction, kind, seq, msgid = HEADER.unpack(header)
        peer = b"B" if self.role == b"A" else b"A"
        if (magic, sid, direction) != (b"VLC1", self.sid, peer) or kind not in (b"V", b"K"):
            raise ValueError("Wrong protocol, peer or session")
        try:
            body, stats = cascade(record[HEADER.size:], header, keys(self.master,sid,direction,kind), True)
        except (InvalidTag, CryptoError) as error:
            raise ValueError("Integrity verification failed") from error
        if seq <= self.received:
            raise ValueError("Duplicate or stale sequence")
        if kind == b"V":
            samples(body)
        elif body != b"verified":
            raise ValueError("Invalid acknowledgement")
        self.received = seq
        return kind, msgid, body, stats


def handshake(sock, role, master):
    if role not in (b"A", b"B") or len(master) != 32:
        raise ValueError("Invalid role or key")
    local = os.urandom(32)
    send_frame(sock, role + local)
    remote = read_frame(sock)
    if len(remote) != 33 or remote[:1] != (b"B" if role == b"A" else b"A"):
        raise ValueError("Invalid peer greeting")
    ordered = local + remote[1:] if role == b"A" else remote[1:] + local
    return Session(master, hashlib.sha256(b"VoiceLink/1" + ordered).digest()[:16], role)
