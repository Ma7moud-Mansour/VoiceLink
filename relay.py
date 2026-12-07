"""Explicit two-party VoiceLink TCP relay. Run on laptop M."""
import argparse
import array
import base64
import hashlib
import hmac
import io
import math
import os
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import wave
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from cryptography.hazmat.primitives.asymmetric import rsa

from evidence import FIELDS, event
from voice_protocol import (
    GCM_TAG_BYTES, HEADER, HELLO_BYTES, HMAC_BYTES, LISTENER_PREFIX, LIVE_BYTES, LIVE_END, LIVE_PCM,
    LIVE_START, MAGIC, NONCE_BYTES, PROTOCOL, RATE, RECORD_OVERHEAD, RSA_BITS, RSA_BYTES, RSA_EXPONENT,
    UNAUTH_MAGIC, Session, make_wav, read_frame, samples, send_frame, unauthenticated_mac_key,
)


DISCOVERY_PORT = 4181
DISCOVERY_PROBE_PREFIX = b"VOICELINK_DISCOVER:"
DISCOVERY_REPLY_PREFIX = b"VOICELINK_RELAY:"


def get_local_ipv4():
    """Return this machine's preferred LAN IPv4 address, or 127.0.0.1 if offline."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        try:
            host_ip = socket.gethostbyname(socket.gethostname())
            return host_ip if host_ip and not host_ip.startswith("127.") else "127.0.0.1"
        except OSError:
            return "127.0.0.1"


def start_discovery_responder(tcp_port, bind_host="0.0.0.0", discovery_port=DISCOVERY_PORT, stop=None):
    """Answer LAN UDP discovery probes so A and B find M automatically on the same Wi-Fi."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_host = "127.0.0.1" if bind_host in ("127.0.0.1", "localhost") else ""
    try:
        sock.bind((listen_host, discovery_port))
    except OSError:
        sock.close()
        return None
    sock.settimeout(0.25)
    stop_event = stop or threading.Event()
    reply = f"{DISCOVERY_REPLY_PREFIX.decode('ascii')}{tcp_port}".encode("ascii")

    def serve():
        try:
            while not stop_event.is_set():
                try:
                    data, addr = sock.recvfrom(256)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data.startswith(DISCOVERY_PROBE_PREFIX):
                    continue
                raw_port = data[len(DISCOVERY_PROBE_PREFIX):].strip()
                try:
                    requested_port = int(raw_port)
                except ValueError:
                    continue
                if requested_port in (0, tcp_port):
                    try:
                        sock.sendto(reply, addr)
                    except OSError:
                        pass
        finally:
            try:
                sock.close()
            except OSError:
                pass

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return stop_event, sock, thread


def close_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


@dataclass(frozen=True)
class RelayFrame:
    utc: str
    sender: str
    recipient: str
    kind: str
    frame_bytes: int
    tail: str


def attenuate_noise(raw_bytes, target_bytes):
    """Turn intercepted ciphertext bytes into comfortable-volume 16-bit PCM static."""
    if not raw_bytes or target_bytes < 2:
        return b"\x00\x00"
    even = target_bytes - (target_bytes % 2)
    if len(raw_bytes) >= even:
        chunk = raw_bytes[:even]
    else:
        repeats = (even // len(raw_bytes)) + 1
        chunk = (raw_bytes * repeats)[:even]
    samples = array.array("h")
    samples.frombytes(chunk)
    if sys.byteorder == "big":
        samples.byteswap()
    for i in range(len(samples)):
        samples[i] >>= 3
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


def shannon_entropy(data):
    """Compute Shannon entropy (bits/byte) over up to 64 KiB of bytes."""
    sample = data[:65536]
    total = len(sample)
    if not total:
        return 0.0
    counts = Counter(sample)
    entropy = -sum((c / total) * math.log2(c / total) for c in counts.values())
    return round(entropy, 3)


def mitm_handshake_pair(left, hello_a, right, hello_b, mitm_key, mitm_private):
    """Silently proxy the RSA handshake using a compromised endpoint key."""
    context = PROTOCOL + b"/hello/"
    body_a, tag_a = hello_a[:-HMAC_BYTES], hello_a[-HMAC_BYTES:]
    body_b, tag_b = hello_b[:-HMAC_BYTES], hello_b[-HMAC_BYTES:]
    if (not hmac.compare_digest(tag_a, hmac.digest(mitm_key, context + body_a, "sha256"))
            or not hmac.compare_digest(tag_b, hmac.digest(mitm_key, context + body_b, "sha256"))):
        return None
    mod_a = int.from_bytes(body_a[-RSA_BYTES:], "big")
    mod_b = int.from_bytes(body_b[-RSA_BYTES:], "big")
    if mod_a.bit_length() != RSA_BITS or mod_b.bit_length() != RSA_BITS:
        return None
    pub_a = rsa.RSAPublicNumbers(RSA_EXPONENT, mod_a).public_key()
    pub_b = rsa.RSAPublicNumbers(RSA_EXPONENT, mod_b).public_key()

    mitm_mod = mitm_private.public_key().public_numbers().n.to_bytes(RSA_BYTES, "big")
    fake_b_body = b"B" + MAGIC + os.urandom(32) + mitm_mod
    fake_a_body = b"A" + MAGIC + os.urandom(32) + mitm_mod
    fake_hello_b = fake_b_body + hmac.digest(mitm_key, context + fake_b_body, "sha256")
    fake_hello_a = fake_a_body + hmac.digest(mitm_key, context + fake_a_body, "sha256")

    send_frame(left, fake_hello_b)
    send_frame(right, fake_hello_a)

    sid_a = hashlib.sha256(PROTOCOL + b"/session/" + body_a + fake_b_body).digest()[:16]
    sid_b = hashlib.sha256(PROTOCOL + b"/session/" + fake_a_body + body_b).digest()[:16]
    session_a = Session(mitm_key, sid_a, b"B", mitm_private, pub_a)
    session_b = Session(mitm_key, sid_b, b"A", mitm_private, pub_b)
    return session_a, session_b


def mitm_unauthenticated_handshake_pair(left, hello_a, right, hello_b, mitm_private):
    """Keyless RSA-MITM proxy against an unauthenticated handshake (no pre-shared key needed)."""
    context = PROTOCOL + b"/unauth-hello/"
    body_a, tag_a = hello_a[:-HMAC_BYTES], hello_a[-HMAC_BYTES:]
    body_b, tag_b = hello_b[:-HMAC_BYTES], hello_b[-HMAC_BYTES:]
    if (not body_a.startswith(b"A" + UNAUTH_MAGIC) or not body_b.startswith(b"B" + UNAUTH_MAGIC)
            or not hmac.compare_digest(tag_a, hashlib.sha256(context + body_a).digest())
            or not hmac.compare_digest(tag_b, hashlib.sha256(context + body_b).digest())):
        return None
    mod_a = int.from_bytes(body_a[-RSA_BYTES:], "big")
    mod_b = int.from_bytes(body_b[-RSA_BYTES:], "big")
    if mod_a.bit_length() != RSA_BITS or mod_b.bit_length() != RSA_BITS:
        return None
    pub_a = rsa.RSAPublicNumbers(RSA_EXPONENT, mod_a).public_key()
    pub_b = rsa.RSAPublicNumbers(RSA_EXPONENT, mod_b).public_key()

    mitm_mod = mitm_private.public_key().public_numbers().n.to_bytes(RSA_BYTES, "big")
    fake_b_body = b"B" + UNAUTH_MAGIC + os.urandom(32) + mitm_mod
    fake_a_body = b"A" + UNAUTH_MAGIC + os.urandom(32) + mitm_mod
    fake_hello_b = fake_b_body + hashlib.sha256(context + fake_b_body).digest()
    fake_hello_a = fake_a_body + hashlib.sha256(context + fake_a_body).digest()

    send_frame(left, fake_hello_b)
    send_frame(right, fake_hello_a)

    sid_a = hashlib.sha256(PROTOCOL + b"/session/" + body_a + fake_b_body).digest()[:16]
    sid_b = hashlib.sha256(PROTOCOL + b"/session/" + fake_a_body + body_b).digest()[:16]
    session_a = Session(unauthenticated_mac_key(sid_a), sid_a, b"B", mitm_private, pub_a)
    session_b = Session(unauthenticated_mac_key(sid_b), sid_b, b"A", mitm_private, pub_b)
    return session_a, session_b


def _parse_riff_wav(raw):
    """Parse PCM, IEEE-Float, and WAVE_FORMAT_EXTENSIBLE RIFF WAV files into float mono samples."""
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return None
    pos = 12
    fmt = None
    data = None
    while pos + 8 <= len(raw):
        chunk_id = raw[pos:pos + 4]
        chunk_size, = struct.unpack_from("<I", raw, pos + 4)
        body_start = pos + 8
        body_end = min(len(raw), body_start + chunk_size)
        if chunk_id == b"fmt " and body_end - body_start >= 16:
            fmt = raw[body_start:body_end]
        elif chunk_id == b"data":
            data = raw[body_start:body_end]
        pos = body_start + chunk_size + (chunk_size & 1)
    if fmt is None or data is None:
        return None
    tag, channels, rate, _byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    if tag == 0xFFFE and len(fmt) >= 40:
        tag, = struct.unpack_from("<H", fmt, 24)
    if tag not in (1, 3) or channels < 1 or rate <= 0 or bits not in (8, 16, 24, 32, 64):
        return None
    bytes_per_sample = bits // 8
    frame_bytes = max(block_align, channels * bytes_per_sample)
    max_frames = min(len(data) // frame_bytes, rate * 60)
    if max_frames <= 0:
        return None
    clipped = data[:max_frames * frame_bytes]

    # Decode interleaved samples into normalized [-1.0, 1.0] mono floats
    if tag == 1 and bits == 16:
        arr = array.array("h")
        arr.frombytes(clipped)
        if sys.byteorder == "big":
            arr.byteswap()
        if channels == 1:
            return rate, [s / 32768.0 for s in arr]
        return rate, [sum(arr[i:i + channels]) / (channels * 32768.0) for i in range(0, len(arr), channels)]
    if tag == 1 and bits == 8:
        if channels == 1:
            return rate, [(b - 128) / 128.0 for b in clipped]
        return rate, [sum(clipped[i:i + channels]) / (channels * 128.0) - 1.0
                      for i in range(0, len(clipped), channels)]
    if tag == 1 and bits == 24:
        mono = []
        step = channels * 3
        for off in range(0, len(clipped), step):
            acc = 0.0
            for ch in range(channels):
                p = off + ch * 3
                val = int.from_bytes(clipped[p:p + 3], "little", signed=True)
                acc += val / 8388608.0
            mono.append(acc / channels)
        return rate, mono
    if tag == 1 and bits == 32:
        arr = array.array("i")
        arr.frombytes(clipped)
        if sys.byteorder == "big":
            arr.byteswap()
        if channels == 1:
            return rate, [s / 2147483648.0 for s in arr]
        return rate, [sum(arr[i:i + channels]) / (channels * 2147483648.0) for i in range(0, len(arr), channels)]
    if tag == 3 and bits in (32, 64):
        code = "f" if bits == 32 else "d"
        arr = array.array(code)
        arr.frombytes(clipped)
        if sys.byteorder == "big":
            arr.byteswap()
        if channels == 1:
            return rate, list(arr)
        return rate, [sum(arr[i:i + channels]) / channels for i in range(0, len(arr), channels)]
    return None


def _ffmpeg_to_voicelink_wav(raw):
    exe = shutil.which("ffmpeg")
    if not exe:
        return None
    proc = subprocess.run(
        [exe, "-v", "error", "-i", "pipe:0", "-t", "60", "-ac", "1", "-ar", str(RATE),
         "-acodec", "pcm_s16le", "-f", "wav", "pipe:1"],
        input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if proc.returncode == 0 and proc.stdout:
        return proc.stdout
    return None


def normalize_wav_bytes(raw):
    """Convert PCM, Float32/64, 24-bit, Extensible, or ffmpeg-readable audio to 16 kHz mono WAV."""
    try:
        return raw, samples(raw)
    except ValueError:
        pass
    parsed = _parse_riff_wav(raw)
    if parsed is None:
        converted = _ffmpeg_to_voicelink_wav(raw)
        if converted is not None:
            return converted, samples(converted)
        if raw[:4] != b"RIFF":
            raise ValueError("File is not a real WAV (may be M4A/MP3/OGG). Convert to WAV or click 'Use captured'.")
        raise ValueError("Unsupported compressed WAV codec. Export as PCM WAV or click 'Use captured'.")
    rate, mono = parsed
    if rate != RATE:
        out_len = max(1, min(RATE * 60, int(len(mono) * RATE / rate)))
        scale = rate / RATE
        max_idx = len(mono) - 1
        resampled = []
        for i in range(out_len):
            pos = i * scale
            idx = int(pos)
            frac = pos - idx
            s0 = mono[idx]
            s1 = mono[min(idx + 1, max_idx)]
            resampled.append(s0 + (s1 - s0) * frac)
        mono = resampled
    out = array.array("h", (max(-32768, min(32767, int(round(s * 32767.0)))) for s in mono))
    if sys.byteorder == "big":
        out.byteswap()
    pcm = out.tobytes()
    return make_wav(pcm), pcm


def reverse_pcm_samples(pcm):
    """Reverse 16-bit PCM samples in a live block (keeps sender timbre, audibly scrambled)."""
    arr = array.array("h")
    arr.frombytes(pcm)
    if sys.byteorder == "big":
        arr.byteswap()
    arr.reverse()
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def splice_voice_wav(wav_bytes, cut_start_s, cut_end_s):
    """Remove [cut_start_s, cut_end_s] from a sender WAV, keeping valid 16 kHz PCM."""
    pcm = samples(wav_bytes)
    total_frames = len(pcm) // 2
    start = max(0, min(total_frames, int(float(cut_start_s) * RATE)))
    end = max(start, min(total_frames, int(float(cut_end_s) * RATE)))
    modified = pcm[:start * 2] + pcm[end * 2:]
    if len(modified) < RATE // 5:
        half = (total_frames // 2) * 2
        modified = pcm[half:] if half > 0 else pcm
    kept_s = len(modified) / (2 * RATE)
    detail = f"Cut {cut_start_s:.1f}s-{cut_end_s:.1f}s from sender voice ({kept_s:.1f}s kept)"
    return make_wav(modified), detail


class ActiveConfig:
    """Thread-safe live Active MITM attack settings controlled by Relay Monitor."""

    def __init__(self):
        self.lock = threading.Lock()
        self.mode = "off"
        self.armed = False
        self.cut_start_s = 0.0
        self.cut_end_s = 1.5
        self.replace_wav = None
        self.replace_pcm = None
        self.replace_name = ""
        self.live_offset = 0
        self.live_block_index = 0

    def update(self, msg):
        with self.lock:
            self.mode = msg.get("mode", "off")
            self.armed = bool(msg.get("armed", False))
            self.cut_start_s = max(0.0, float(msg.get("cut_start_s", 0.0)))
            self.cut_end_s = max(self.cut_start_s, float(msg.get("cut_end_s", 1.5)))
            wav_b64 = msg.get("replace_wav_b64")
            path = msg.get("replace_path")
            if wav_b64:
                raw = base64.b64decode(wav_b64)
                self.replace_wav, self.replace_pcm = normalize_wav_bytes(raw)
                self.replace_name = msg.get("replace_name") or "captured_sender.wav"
            elif path is not None:
                if not path:
                    self.replace_wav = None
                    self.replace_pcm = None
                    self.replace_name = ""
                else:
                    raw = open(path, "rb").read()
                    self.replace_wav, self.replace_pcm = normalize_wav_bytes(raw)
                    self.replace_name = os.path.basename(path)
            self.live_offset = 0
            self.live_block_index = 0

    def reset_live(self):
        with self.lock:
            self.live_offset = 0
            self.live_block_index = 0

    def snapshot(self):
        with self.lock:
            return (self.mode, self.armed, self.cut_start_s, self.cut_end_s,
                    self.replace_wav, self.replace_pcm, self.replace_name)

    def next_live_slice(self):
        with self.lock:
            pcm = self.replace_pcm
            if not pcm:
                return None
            out = bytearray()
            while len(out) < LIVE_BYTES:
                take = min(LIVE_BYTES - len(out), len(pcm) - self.live_offset)
                out.extend(pcm[self.live_offset:self.live_offset + take])
                self.live_offset = (self.live_offset + take) % len(pcm)
            return bytes(out)

    def next_live_index(self):
        with self.lock:
            idx = self.live_block_index
            self.live_block_index += 1
            return idx


def serve_pair(left, right, observe=print, evidence=None, on_frame=None, on_shared=None,
               mitm_sessions=None, on_intercept=None, active_config=None, on_active=None):
    observer_lock = threading.Lock()
    mitm_lock = threading.Lock()
    live_active = {"A": False, "B": False}

    def forward(source, destination, role, peer):
        try:
            while True:
                data = read_frame(source)
                if data.startswith(LISTENER_PREFIX):
                    record = data[len(LISTENER_PREFIX):]
                    if role == "A" and on_shared and RECORD_OVERHEAD < len(record) <= RECORD_OVERHEAD + LIVE_BYTES + 1:
                        with observer_lock:
                            on_shared(record)
                    continue
                decrypted_plain = None
                outbound = data
                active_evt = None
                cfg = active_config.snapshot() if active_config is not None else ("off", False, 0.0, 0.0, None, None, "")
                a_mode, a_armed, cut_s, cut_e, rep_wav, rep_pcm, rep_name = cfg
                attack_ready = a_armed and a_mode != "off"

                if mitm_sessions is not None and len(data) >= RECORD_OVERHEAD:
                    rx_session = mitm_sessions[0] if role == "A" else mitm_sessions[1]
                    tx_session = mitm_sessions[1] if role == "A" else mitm_sessions[0]
                    try:
                        with mitm_lock:
                            dec_kind, dec_mid, decrypted_plain, _ = rx_session.open(data)
                            forward_plain = decrypted_plain
                            if dec_kind == b"L" and decrypted_plain == LIVE_START and active_config is not None:
                                active_config.reset_live()
                            if attack_ready and dec_kind in (b"V", b"L"):
                                if a_mode == "splice":
                                    if dec_kind == b"V":
                                        forward_plain, detail = splice_voice_wav(decrypted_plain, cut_s, cut_e)
                                        active_evt = {
                                            "mode": "splice", "sender": role, "recipient": peer, "kind": "Voice",
                                            "orig_sha256": hashlib.sha256(decrypted_plain).hexdigest(),
                                            "mod_sha256": hashlib.sha256(forward_plain).hexdigest(),
                                            "blocked": False, "detail": detail,
                                        }
                                    elif dec_kind == b"L" and decrypted_plain[:1] == LIVE_PCM:
                                        idx = active_config.next_live_index()
                                        scrambled = reverse_pcm_samples(decrypted_plain[1:])
                                        forward_plain = LIVE_PCM + scrambled
                                        active_evt = {
                                            "mode": "splice", "sender": role, "recipient": peer, "kind": "Live",
                                            "orig_sha256": hashlib.sha256(decrypted_plain).hexdigest(),
                                            "mod_sha256": hashlib.sha256(forward_plain).hexdigest(),
                                            "blocked": False,
                                            "detail": f"Spliced/reversed {role}'s live voice block #{idx + 1} in real time",
                                        }
                                elif a_mode == "replace":
                                    if rep_wav is None or rep_pcm is None:
                                        active_evt = {
                                            "mode": "replace", "sender": role, "recipient": peer,
                                            "kind": "Voice" if dec_kind == b"V" else "Live",
                                            "orig_sha256": "", "mod_sha256": "", "blocked": True,
                                            "detail": "Choose a WAV or click Use captured before arming Replace.",
                                        }
                                    elif dec_kind == b"V":
                                        forward_plain = rep_wav
                                        active_evt = {
                                            "mode": "replace", "sender": role, "recipient": peer, "kind": "Voice",
                                            "orig_sha256": hashlib.sha256(decrypted_plain).hexdigest(),
                                            "mod_sha256": hashlib.sha256(forward_plain).hexdigest(),
                                            "blocked": False,
                                            "detail": f"Replaced {role}'s voice note with {rep_name} ({len(rep_pcm)/(2*RATE):.1f}s)",
                                        }
                                    elif dec_kind == b"L" and decrypted_plain[:1] == LIVE_PCM:
                                        chunk = active_config.next_live_slice()
                                        if chunk:
                                            forward_plain = LIVE_PCM + chunk
                                            active_evt = {
                                                "mode": "replace", "sender": role, "recipient": peer, "kind": "Live",
                                                "orig_sha256": hashlib.sha256(decrypted_plain).hexdigest(),
                                                "mod_sha256": hashlib.sha256(forward_plain).hexdigest(),
                                                "blocked": False,
                                                "detail": f"Injected {rep_name} into {role} → {peer} live call",
                                            }
                            outbound, _ = tx_session.seal(dec_kind, dec_mid, forward_plain)
                    except ValueError:
                        decrypted_plain = None
                        outbound = data

                if attack_ready and len(outbound) >= RECORD_OVERHEAD:
                    m_magic, _, m_sender, m_kind, _, _ = HEADER.unpack_from(outbound)
                    if m_magic == MAGIC and m_sender == role.encode() and m_kind in (b"V", b"L"):
                        c_len = len(outbound) - RECORD_OVERHEAD
                        is_live_pcm = (m_kind == b"L" and c_len == LIVE_BYTES + 1)
                        if a_mode == "tamper" and (m_kind == b"V" or is_live_pcm):
                            before_hash = hashlib.sha256(outbound).hexdigest()
                            mutated = bytearray(outbound)
                            mutated[HEADER.size + RSA_BYTES + NONCE_BYTES] ^= 1
                            outbound = bytes(mutated)
                            active_evt = {
                                "mode": "tamper", "sender": role, "recipient": peer,
                                "kind": "Voice" if m_kind == b"V" else "Live",
                                "orig_sha256": before_hash,
                                "mod_sha256": hashlib.sha256(outbound).hexdigest(),
                                "blocked": False,
                                "detail": "Flipped ciphertext byte — B rejects at HMAC-SHA256",
                            }
                        elif a_mode in ("splice", "replace") and mitm_sessions is None and (m_kind == b"V" or is_live_pcm):
                            active_evt = {
                                "mode": a_mode, "sender": role, "recipient": peer,
                                "kind": "Voice" if m_kind == b"V" else "Live",
                                "orig_sha256": hashlib.sha256(outbound).hexdigest(),
                                "mod_sha256": hashlib.sha256(outbound).hexdigest(),
                                "blocked": True,
                                "detail": "Blocked: keyless relay cannot modify plaintext without endpoint.key",
                            }

                send_frame(destination, outbound)
                row = None
                label = "Unknown"
                tail = ""
                intercept = None
                if len(data) >= RECORD_OVERHEAD:
                    magic, sid, sender, kind, seq, mid = HEADER.unpack_from(data)
                    if magic == MAGIC and sender == role.encode() and kind in (b"V", b"K", b"L", b"C"):
                        label = {b"V": "Voice", b"K": "ACK", b"L": "Live", b"C": "Share notice"}[kind]
                        if kind in (b"V", b"K"):
                            row = event(sid, mid, role if kind == b"V" else peer, "M",
                                        "voice forwarded" if kind == b"V" else "ack forwarded",
                                        frame_bytes=len(data) + 4)
                        cipher_end = len(data) - HMAC_BYTES - GCM_TAG_BYTES
                        cipher_start = HEADER.size + RSA_BYTES + NONCE_BYTES
                        ciphertext = data[cipher_start:cipher_end]
                        tail = ciphertext[-8:].hex() if ciphertext else ""
                        if on_intercept and kind in (b"V", b"L"):
                            intercept = {
                                "sender": role,
                                "recipient": peer,
                                "kind": label,
                                "seq": seq,
                                "sid": sid.hex()[:12],
                                "frame_bytes": len(data) + 4,
                                "cipher_bytes": len(ciphertext),
                                "entropy": shannon_entropy(ciphertext),
                                "rsa_hex": data[HEADER.size:HEADER.size + 12].hex(),
                                "rsa_wrap": base64.b64encode(data[HEADER.size:HEADER.size + RSA_BYTES]).decode("ascii"),
                                "cipher_hex": ciphertext[:12].hex(),
                                "hmac_hex": data[-HMAC_BYTES:-HMAC_BYTES + 12].hex(),
                                "decrypted": decrypted_plain is not None,
                            }
                            if kind == b"L":
                                if len(ciphertext) == LIVE_BYTES + 1:
                                    intercept["live_phase"] = "pcm"
                                    intercept["noise_pcm"] = base64.b64encode(
                                        attenuate_noise(ciphertext[1:], LIVE_BYTES)
                                    ).decode("ascii")
                                    if decrypted_plain and decrypted_plain[:1] == LIVE_PCM:
                                        intercept["plain_pcm"] = base64.b64encode(
                                            decrypted_plain[1:]
                                        ).decode("ascii")
                                    intercept["sample_record"] = base64.b64encode(data).decode("ascii")
                                else:
                                    if decrypted_plain == LIVE_START:
                                        phase = "start"
                                        live_active[role] = True
                                    elif decrypted_plain == LIVE_END:
                                        phase = "end"
                                        live_active[role] = False
                                    else:
                                        live_active[role] = not live_active[role]
                                        phase = "start" if live_active[role] else "end"
                                    intercept["live_phase"] = phase
                            elif kind == b"V":
                                noise_len = min(len(ciphertext), RATE * 2 * 3)
                                intercept["noise_pcm"] = base64.b64encode(
                                    attenuate_noise(ciphertext, noise_len)
                                ).decode("ascii")
                                if decrypted_plain is not None:
                                    intercept["plain_wav"] = base64.b64encode(decrypted_plain).decode("ascii")
                utc = row[0] if row else datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                with observer_lock:
                    if observe:
                        observe(f"{time.strftime('%H:%M:%S')} {role} -> {peer} {label} {len(data)} bytes | tail {tail}")
                    if evidence and row:
                        evidence(row)
                    if on_frame:
                        on_frame(RelayFrame(utc, role, peer, label, len(data) + 4, tail))
                    if on_intercept and intercept:
                        on_intercept(intercept)
                    if on_active and active_evt:
                        on_active(active_evt)
        except (ValueError, OSError, EOFError):
            close_socket(source)
            close_socket(destination)
    worker = threading.Thread(target=forward, args=(left, right, "A", "B"), daemon=True)
    worker.start()
    forward(right, left, "B", "A")
    worker.join()


def accept_pair(server, pairing_timeout=30, stop=None, mitm_key=None, mitm_private=None, on_mitm=None):
    """Pair opposite roles, releasing a waiting endpoint if it leaves."""
    pending = None
    try:
        while True:
            if stop is not None and stop.is_set():
                raise InterruptedError("Relay stopped")
            readers = [server]
            timeout = None
            if pending:
                readers.append(pending[0])
                timeout = max(0, pending[2] - time.monotonic())
            if stop is not None:
                timeout = min(timeout, 0.2) if timeout is not None else 0.2
            ready, _, _ = select.select(readers, [], [], timeout)
            if pending and (pending[0] in ready or time.monotonic() >= pending[2]):
                close_socket(pending[0])
                pending = None
            if server not in ready:
                continue
            client, _ = server.accept()
            try:
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                client.settimeout(5)
                greeting = read_frame(client, limit=HELLO_BYTES)
                valid_prefixes = (b"A" + MAGIC, b"B" + MAGIC, b"A" + UNAUTH_MAGIC, b"B" + UNAUTH_MAGIC)
                if len(greeting) != HELLO_BYTES or not greeting.startswith(valid_prefixes):
                    raise ValueError("Invalid endpoint greeting")
                client.settimeout(None)
            except (OSError, EOFError, ValueError):
                close_socket(client)
                continue
            if pending and (time.monotonic() >= pending[2]
                            or select.select([pending[0]], [], [], 0)[0]):
                close_socket(pending[0])
                pending = None
            if pending is None:
                pending = client, greeting, time.monotonic() + pairing_timeout
                continue
            first, first_greeting, _ = pending
            if first_greeting[:1] == greeting[:1] or first_greeting[1:5] != greeting[1:5]:
                close_socket(client)
                continue
            pending = None
            left, hello_a, right, hello_b = (
                (first, first_greeting, client, greeting)
                if first_greeting[:1] == b"A"
                else (client, greeting, first, first_greeting)
            )
            try:
                left.settimeout(5)
                right.settimeout(5)
                sessions = None
                is_unauth = hello_a[1:5] == UNAUTH_MAGIC
                if is_unauth:
                    priv = mitm_private or rsa.generate_private_key(
                        public_exponent=RSA_EXPONENT, key_size=RSA_BITS
                    )
                    sessions = mitm_unauthenticated_handshake_pair(left, hello_a, right, hello_b, priv)
                    if on_mitm:
                        on_mitm(sessions, "keyless_rsa_mitm" if sessions is not None else "keyless")
                elif mitm_key is not None and mitm_private is not None:
                    sessions = mitm_handshake_pair(left, hello_a, right, hello_b, mitm_key, mitm_private)
                    if on_mitm:
                        on_mitm(sessions, "compromised" if sessions is not None else "key_mismatch")
                if sessions is None:
                    send_frame(left, hello_b)
                    send_frame(right, hello_a)
                left.settimeout(None)
                right.settimeout(None)
            except OSError:
                close_socket(left)
                close_socket(right)
                continue
            return left, right
    finally:
        if pending:
            close_socket(pending[0])


if __name__ == "__main__":
    import csv
    import json
    from contextlib import ExitStack
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=4180)
    parser.add_argument("--discovery-port", type=int, default=DISCOVERY_PORT,
                        help="UDP port for same-Wi-Fi auto-discovery")
    parser.add_argument("--no-discovery", action="store_true",
                        help="Disable UDP LAN auto-discovery responder")
    parser.add_argument("--evidence", type=Path, help="Write relay evidence to a new CSV")
    parser.add_argument("--mitm-key", type=Path, help="Optional compromised 32-byte key for passive MITM demo")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    mitm_key = mitm_private = None
    if args.mitm_key:
        mitm_key = args.mitm_key.read_bytes()
        if len(mitm_key) != 32:
            parser.exit(1, "MITM key must be 32 bytes.\n")
    if args.mitm_key or args.json:
        mitm_private = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
    with ExitStack() as stack:
        server = stack.enter_context(socket.create_server((args.host, args.port)))
        bound_host, bound_port = server.getsockname()[:2]
        discovery = None
        if not args.no_discovery:
            discovery = start_discovery_responder(bound_port, bind_host=args.host,
                                                  discovery_port=args.discovery_port)
            if discovery is not None:
                disc_stop, disc_sock, _ = discovery
                stack.callback(disc_sock.close)
                stack.callback(disc_stop.set)
        lan_ip = get_local_ipv4() if args.host in ("0.0.0.0", "") else bound_host
        writer = output = None
        if args.evidence:
            output = stack.enter_context(args.evidence.open("x", newline="", encoding="utf-8"))
            writer = csv.writer(output)
            writer.writerow(FIELDS)
            output.flush()

        def record(row):
            if writer is not None:
                writer.writerow(row)
                output.flush()
            if args.json:
                print(json.dumps({"type": "journey", "row": row}), flush=True)

        observer = None
        on_intercept = None
        on_active = None
        active_config = ActiveConfig()
        if args.json:
            def read_commands():
                for raw_line in sys.stdin:
                    raw_line = raw_line.strip()
                    if not raw_line:
                        continue
                    try:
                        cmd = json.loads(raw_line)
                        if cmd.get("cmd") == "active_config":
                            active_config.update(cmd)
                            print(json.dumps({"type": "active_ack", "mode": active_config.mode,
                                              "armed": active_config.armed}), flush=True)
                    except (OSError, ValueError) as error:
                        print(json.dumps({"type": "active_error", "error": str(error)}), flush=True)

            threading.Thread(target=read_commands, daemon=True).start()
            print(json.dumps({"type": "listening", "host": bound_host, "port": bound_port,
                              "lan_ip": lan_ip, "discovery_active": discovery is not None,
                              "mitm_key_loaded": mitm_key is not None}), flush=True)

            def on_frame(frame):
                print(json.dumps({"type": "frame", **asdict(frame)}), flush=True)

            def on_shared(record):
                protected = base64.b64encode(record).decode("ascii")
                print(json.dumps({"type": "shared_audio", "record": protected}), flush=True)

            def on_intercept(payload):
                print(json.dumps({"type": "intercepted", **payload}), flush=True)

            def on_active(payload):
                print(json.dumps({"type": "active_event", **payload}), flush=True)
        else:
            on_frame = None
            on_shared = None
            observer = lambda line: print(line, flush=True)
            print(f"Listening on {args.host}:{args.port}. Waiting for both laptops.", flush=True)
        while True:
            active_mitm = [None, "keyless"]

            def set_mitm(sessions, mode="keyless"):
                active_mitm[0] = sessions
                active_mitm[1] = mode

            peers = accept_pair(server, mitm_key=mitm_key, mitm_private=mitm_private, on_mitm=set_mitm)
            if args.json:
                print(json.dumps({"type": "paired", "mitm_mode": active_mitm[1]}), flush=True)
            serve_pair(*peers, observe=observer, evidence=record if writer or args.json else None,
                       on_frame=on_frame, on_shared=on_shared,
                       mitm_sessions=active_mitm[0], on_intercept=on_intercept,
                       active_config=active_config, on_active=on_active)
            if args.json:
                print(json.dumps({"type": "unpaired"}), flush=True)
