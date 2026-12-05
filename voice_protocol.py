"""VoiceLink records protected by AES-GCM, RSA-OAEP and HMAC."""
import hashlib
import hmac
import io
import os
import struct
import time
import wave
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

LIMIT = 4 * 1024 * 1024
MAGIC = b"VLC3"
UNAUTH_MAGIC = b"VLU3"
HEADER = struct.Struct("!4s16sccQ16s")
RSA_BITS = 3072
RSA_BYTES = RSA_BITS // 8
RSA_EXPONENT = 65537
NONCE_BYTES = 12
GCM_TAG_BYTES = 16
HMAC_BYTES = hashlib.sha256().digest_size
HELLO_BYTES = 1 + len(MAGIC) + 32 + RSA_BYTES + HMAC_BYTES
RECORD_OVERHEAD = HEADER.size + NONCE_BYTES + GCM_TAG_BYTES + RSA_BYTES + HMAC_BYTES
LAYERS = ("AES-256-GCM", "RSA-OAEP-SHA256", "HMAC-SHA256")
PROTOCOL = b"VoiceLink/3"
RATE = 16_000
RECORD_SECONDS = 60
LIVE_FRAMES = RATE // 10
LIVE_BYTES = LIVE_FRAMES * 2
LIVE_START, LIVE_PCM, LIVE_END = b"\x01", b"\x02", b"\x03"
LISTENER_PREFIX = b"VLM3"
SHARE_STARTED, SHARE_ENDED = b"\x01", b"\x00"
RECORD_KINDS = (b"V", b"K", b"L", b"C")
OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(),
                    label=PROTOCOL + b"/wrap")


def exact(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(min(65536, size - len(result)))
        if not chunk:
            raise EOFError("Peer disconnected")
        result.extend(chunk)
    return bytes(result)


def read_frame(sock, limit=LIMIT):
    size, = struct.unpack("!I", exact(sock, 4))
    if not 0 < size <= limit:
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
        audio.setparams((1, 2, RATE, 0, "NONE", ""))
        audio.writeframes(pcm)
    return out.getvalue()


def samples(wav):
    try:
        with wave.open(io.BytesIO(wav), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, RATE):
                raise ValueError("Use a mono 16 kHz 16-bit PCM WAV")
            frames = audio.getnframes()
            if not 0 < frames <= RATE * 65:
                raise ValueError("Use a recording up to 65 seconds")
            pcm = audio.readframes(frames)
            if len(pcm) != frames * 2:
                raise ValueError("Incomplete recording")
            return pcm
    except (wave.Error, EOFError) as error:
        raise ValueError("Invalid WAV") from error


def authentication_key(master, session, direction, kind):
    if len(master) != 32:
        raise ValueError("Endpoint key must be 32 bytes")
    return HKDF(algorithm=hashes.SHA256(), length=HMAC_BYTES, salt=session,
                info=PROTOCOL + b"/record-mac/" + direction + kind).derive(master)


def measurement(layer, before, after, started):
    return LAYERS[layer], before, after, (time.perf_counter_ns() - started) / 1e6


def validate_live(payload):
    if payload in (LIVE_START, LIVE_END):
        return
    if payload[:1] != LIVE_PCM or len(payload) != LIVE_BYTES + 1:
        raise ValueError("Invalid live audio record")


def validate_share_notice(direction, payload):
    if direction != b"A" or payload not in (SHARE_STARTED, SHARE_ENDED):
        raise ValueError("Invalid A sharing notice")


@dataclass
class Session:
    master: bytes = field(repr=False)
    sid: bytes
    role: bytes
    private_key: rsa.RSAPrivateKey = field(repr=False)
    peer_public_key: rsa.RSAPublicKey = field(repr=False)
    sent: int = 0
    received: int = 0

    def seal(self, kind, msgid, payload):
        if kind not in RECORD_KINDS or len(msgid) != 16:
            raise ValueError("Invalid record")
        if len(payload) + RECORD_OVERHEAD > LIMIT:
            raise ValueError("Frame size outside allowed range")
        if kind == b"L":
            validate_live(payload)
        elif kind == b"C":
            validate_share_notice(self.role, payload)
        self.sent += 1
        header = HEADER.pack(MAGIC, self.sid, self.role, kind, self.sent, msgid)
        mac_key = authentication_key(self.master, self.sid, self.role, kind)

        started = time.perf_counter_ns()
        aes_key = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(NONCE_BYTES)
        encrypted = nonce + AESGCM(aes_key).encrypt(nonce, payload, header)
        stats = [measurement(0, len(payload), len(encrypted), started)]

        started = time.perf_counter_ns()
        body = self.peer_public_key.encrypt(aes_key, OAEP) + encrypted
        stats.append(measurement(1, len(encrypted), len(body), started))

        started = time.perf_counter_ns()
        unsigned = header + body
        tag = hmac.digest(mac_key, unsigned, "sha256")
        stats.append(measurement(2, len(body), len(body) + len(tag), started))
        return unsigned + tag, stats

    def open(self, record):
        if len(record) < RECORD_OVERHEAD:
            raise ValueError("Incomplete encrypted record")
        header = record[:HEADER.size]
        magic, sid, direction, kind, seq, msgid = HEADER.unpack(header)
        peer = b"B" if self.role == b"A" else b"A"
        if (magic, sid, direction) != (MAGIC, self.sid, peer) or kind not in RECORD_KINDS:
            raise ValueError("Wrong protocol, peer or session")
        mac_key = authentication_key(self.master, sid, direction, kind)

        started = time.perf_counter_ns()
        unsigned, tag = record[:-HMAC_BYTES], record[-HMAC_BYTES:]
        expected = hmac.digest(mac_key, unsigned, "sha256")
        if not hmac.compare_digest(tag, expected):
            raise ValueError("Integrity verification failed")
        body = unsigned[HEADER.size:]
        stats = [measurement(2, len(body) + HMAC_BYTES, len(body), started)]
        if seq <= self.received:
            raise ValueError("Duplicate or stale sequence")

        try:
            started = time.perf_counter_ns()
            aes_key = self.private_key.decrypt(body[:RSA_BYTES], OAEP)
            if len(aes_key) != 32:
                raise ValueError("Invalid AES-256 key length")
            encrypted = body[RSA_BYTES:]
            stats.append(measurement(1, len(body), len(encrypted), started))

            started = time.perf_counter_ns()
            plain = AESGCM(aes_key).decrypt(encrypted[:NONCE_BYTES], encrypted[NONCE_BYTES:], header)
            stats.append(measurement(0, len(encrypted), len(plain), started))
        except (InvalidTag, ValueError) as error:
            raise ValueError("Integrity verification failed") from error
        if kind == b"V":
            samples(plain)
        elif kind == b"L":
            validate_live(plain)
        elif kind == b"C":
            validate_share_notice(direction, plain)
        elif plain != b"verified":
            raise ValueError("Invalid acknowledgement")
        self.received = seq
        return kind, msgid, plain, stats


def handshake(sock, role, master):
    if role not in (b"A", b"B") or len(master) != 32:
        raise ValueError("Invalid role or key")
    private_key = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
    modulus = private_key.public_key().public_numbers().n.to_bytes(RSA_BYTES, "big")
    local = role + MAGIC + os.urandom(32) + modulus
    context = PROTOCOL + b"/hello/"
    send_frame(sock, local + hmac.digest(master, context + local, "sha256"))
    remote = read_frame(sock, limit=HELLO_BYTES)
    peer = b"B" if role == b"A" else b"A"
    if len(remote) != HELLO_BYTES or not remote.startswith(peer + MAGIC):
        raise ValueError("Invalid peer greeting. Both endpoints must use the current protocol.")
    announcement, tag = remote[:-HMAC_BYTES], remote[-HMAC_BYTES:]
    if not hmac.compare_digest(tag, hmac.digest(master, context + announcement, "sha256")):
        raise ValueError("Peer greeting authentication failed. Choose the same endpoint key on A and B.")
    peer_modulus = int.from_bytes(announcement[-RSA_BYTES:], "big")
    if peer_modulus.bit_length() != RSA_BITS:
        raise ValueError("Invalid RSA public key in the peer greeting")
    public_key = rsa.RSAPublicNumbers(RSA_EXPONENT, peer_modulus).public_key()
    ordered = local + announcement if role == b"A" else announcement + local
    sid = hashlib.sha256(PROTOCOL + b"/session/" + ordered).digest()[:16]
    return Session(master, sid, role, private_key, public_key)


def unauthenticated_mac_key(sid):
    """Public session-derived MAC key used only in the vulnerable unauthenticated RSA demo."""
    return hashlib.sha256(PROTOCOL + b"/unauth-mac/" + sid).digest()


def handshake_unauthenticated(sock, role):
    """Unauthenticated RSA-3072 handshake (no PSK/CA) for demonstrating textbook keyless RSA-MITM."""
    if role not in (b"A", b"B"):
        raise ValueError("Invalid role")
    private_key = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
    modulus = private_key.public_key().public_numbers().n.to_bytes(RSA_BYTES, "big")
    local = role + UNAUTH_MAGIC + os.urandom(32) + modulus
    context = PROTOCOL + b"/unauth-hello/"
    send_frame(sock, local + hashlib.sha256(context + local).digest())
    remote = read_frame(sock, limit=HELLO_BYTES)
    peer = b"B" if role == b"A" else b"A"
    if len(remote) != HELLO_BYTES or not remote.startswith(peer + UNAUTH_MAGIC):
        raise ValueError("Invalid unauthenticated peer greeting. Match the mode on both A and B.")
    announcement, digest = remote[:-HMAC_BYTES], remote[-HMAC_BYTES:]
    if not hmac.compare_digest(digest, hashlib.sha256(context + announcement).digest()):
        raise ValueError("Corrupted unauthenticated peer greeting.")
    peer_modulus = int.from_bytes(announcement[-RSA_BYTES:], "big")
    if peer_modulus.bit_length() != RSA_BITS:
        raise ValueError("Invalid RSA public key in the peer greeting")
    public_key = rsa.RSAPublicNumbers(RSA_EXPONENT, peer_modulus).public_key()
    ordered = local + announcement if role == b"A" else announcement + local
    sid = hashlib.sha256(PROTOCOL + b"/session/" + ordered).digest()[:16]
    return Session(unauthenticated_mac_key(sid), sid, role, private_key, public_key)
