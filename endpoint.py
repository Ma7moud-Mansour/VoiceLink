"""Desktop endpoint transport and WAV I/O. Workers report results through queues."""
import array
import hashlib
import os
import socket
import sys
import threading
import time
from dataclasses import dataclass
from functools import cached_property

from evidence import event
from relay import close_socket
from voice_protocol import LIMIT, RECORD_OVERHEAD, handshake, make_wav, read_frame, samples, send_frame

RATE = 16_000
RECORD_SECONDS = 60
CAPTURE_BYTES = RATE * 2 * RECORD_SECONDS
MAX_WAV_BYTES = LIMIT - RECORD_OVERHEAD


def create_key(path):
    with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
        output.write(os.urandom(32))


def read_key(path):
    with open(path, "rb") as source:
        key = source.read(33)
    if len(key) != 32:
        raise ValueError("Choose a 32-byte endpoint key.")
    return key


def measure_peaks(pcm, columns=96):
    amplitude = array.array("h", pcm)
    if sys.byteorder == "big":
        amplitude.byteswap()
    if not amplitude:
        return ()
    total = len(amplitude)
    count = min(columns, total)
    peaks = []
    for column in range(count):
        block = amplitude[column * total // count:(column + 1) * total // count]
        peaks.append(max(abs(min(block)), abs(max(block))) / 32768)
    return tuple(peaks)


@dataclass(frozen=True)
class Clip:
    wav: bytes
    frame_count: int
    digest: str

    @classmethod
    def from_wav(cls, wav):
        if len(wav) > MAX_WAV_BYTES:
            raise ValueError("This WAV is too large to send.")
        return cls(wav, len(samples(wav)) // 2, hashlib.sha256(wav).hexdigest())

    @classmethod
    def from_file(cls, path):
        with open(path, "rb") as source:
            return cls.from_wav(source.read(MAX_WAV_BYTES + 1))

    @property
    def seconds(self):
        return self.frame_count / RATE

    @cached_property
    def peaks(self):
        return measure_peaks(samples(self.wav))


class Capture:
    def __init__(self, device):
        import sounddevice

        self.data = bytearray()
        self.lock = threading.Lock()
        self.warning = ""
        self.driver_error = sounddevice.PortAudioError
        try:
            self.stream = sounddevice.RawInputStream(
                samplerate=RATE, channels=1, dtype="int16", device=device, callback=self._receive
            )
            try:
                self.stream.start()
            except self.driver_error:
                self.stream.close()
                raise
        except self.driver_error as error:
            raise RuntimeError(str(error)) from error

    def _receive(self, data, _frames, _timing, status):
        with self.lock:
            if status:
                self.warning = str(status)
            remaining = CAPTURE_BYTES - len(self.data)
            if remaining > 0:
                self.data.extend(data[:remaining])

    def snapshot(self):
        with self.lock:
            return len(self.data) / (2 * RATE), bytes(self.data[-2 * RATE:])

    def end(self):
        try:
            try:
                self.stream.stop()
            finally:
                self.stream.close()
        except self.driver_error as error:
            raise RuntimeError(str(error)) from error
        return Clip.from_wav(make_wav(bytes(self.data)))


class Playback:
    def __init__(self, events):
        self.events = events
        self.current = None
        self.device_lock = threading.Lock()

    def start(self, clip):
        self.stop()
        ticket = threading.Event()
        self.current = ticket

        def run():
            try:
                import sounddevice

                pcm = memoryview(samples(clip.wav))
                chunk_size = RATE // 20 * 2
                with self.device_lock:
                    if ticket.is_set():
                        return
                    with sounddevice.RawOutputStream(samplerate=RATE, channels=1, dtype="int16") as stream:
                        for start in range(0, len(pcm), chunk_size):
                            if ticket.is_set():
                                break
                            stop = min(start + chunk_size, len(pcm))
                            stream.write(pcm[start:stop])
                            self.events.put((ticket, "progress", stop / len(pcm)))
            except Exception as error:
                self.events.put((ticket, "error", str(error)))
            finally:
                self.events.put((ticket, "finished", None))

        threading.Thread(target=run, daemon=True).start()

    def stop(self):
        if self.current:
            self.current.set()
            self.current = None


class EndpointConnection:
    """An independent TCP/crypto session with cancellation and serialized writes."""

    def __init__(self, address, role, key, events):
        self.address = address
        self.role = role
        self.peer = "B" if role == "A" else "A"
        self._key = key
        self.events = events
        self.session = None
        self.socket = None
        self.cancelled = threading.Event()
        self._socket_lock = threading.Lock()
        self._write_lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._listen, daemon=True).start()

    def _emit(self, kind, *data):
        self.events.put((self, kind, data))

    def _listen(self):
        greeted = False
        try:
            sock = socket.create_connection(self.address, timeout=5)
            with self._socket_lock:
                if self.cancelled.is_set():
                    close_socket(sock)
                    return
                self.socket = sock
            sock.settimeout(35)
            self.session = handshake(sock, self.role.encode(), self._key)
            sock.settimeout(None)
            greeted = True
            self._emit("connected")
            while not self.cancelled.is_set():
                record = read_frame(sock)
                try:
                    kind, mid, body, stats = self.session.open(record)
                except ValueError as error:
                    self._emit("rejected", str(error))
                    continue
                if kind == b"V":
                    clip = Clip.from_wav(body)
                    row = event(self.session.sid, mid, self.peer, self.role, "voice verified",
                                frame_bytes=len(record) + 4, wav_sha256=clip.digest)
                    self._emit("received", mid, clip, stats, len(record), row)
                    self._send(b"K", mid, b"verified")
                else:
                    row = event(self.session.sid, mid, self.role, self.role, "ack verified",
                                frame_bytes=len(record) + 4)
                    self._emit("ack", mid, time.monotonic(), row)
        except (EOFError, OSError, ValueError) as error:
            if not self.cancelled.is_set():
                if not greeted and isinstance(error, (TimeoutError, EOFError)):
                    self._emit("offline", "The relay did not pair these endpoints. Check that their roles differ.")
                else:
                    self._emit("offline", str(error))
        finally:
            self._close()

    def _send(self, kind, mid, payload):
        with self._write_lock:
            sock = self.socket
            if sock is None or self.cancelled.is_set():
                raise ConnectionError("The connection closed before the note was sent.")
            record, stats = self.session.seal(kind, mid, payload)
            send_frame(sock, record)
            return len(record), stats

    def send(self, mid, clip):
        def run():
            try:
                length, stats = self._send(b"V", mid, clip.wav)
                row = event(self.session.sid, mid, self.role, self.role, "voice sent",
                            frame_bytes=length + 4, wav_sha256=clip.digest)
                self._emit("sent", mid, stats, length, row)
            except (OSError, ValueError) as error:
                if not self.cancelled.is_set():
                    self._emit("offline", str(error))
                self._close()

        threading.Thread(target=run, daemon=True).start()

    def _close(self):
        with self._socket_lock:
            if self.socket is not None:
                close_socket(self.socket)
                self.socket = None

    def disconnect(self):
        self.cancelled.set()
        self._close()
