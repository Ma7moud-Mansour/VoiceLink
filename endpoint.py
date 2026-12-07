"""Desktop endpoint transport, live audio and WAV I/O."""
import array
import hashlib
import os
import queue
import select
import socket
import sys
import threading
import time
from dataclasses import dataclass
from functools import cached_property

from evidence import LiveTurn, event
from relay import (
    DISCOVERY_PORT, DISCOVERY_PROBE_PREFIX, DISCOVERY_REPLY_PREFIX, close_socket, get_local_ipv4,
)
from voice_protocol import (
    LIMIT, LISTENER_PREFIX, LIVE_END, LIVE_FRAMES, LIVE_PCM, LIVE_START, RATE, RECORD_OVERHEAD,
    RECORD_SECONDS, SHARE_ENDED, SHARE_STARTED, Session, handshake, handshake_unauthenticated,
    make_wav, read_frame, samples, send_frame,
)

CAPTURE_BYTES = RATE * 2 * RECORD_SECONDS
MAX_WAV_BYTES = LIMIT - RECORD_OVERHEAD
LIVE_BLOCK_LIMIT = RATE * RECORD_SECONDS // LIVE_FRAMES


def create_key(path):
    with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
        output.write(os.urandom(32))


def read_key(path):
    with open(path, "rb") as source:
        key = source.read(33)
    if len(key) != 32:
        raise ValueError("Choose a 32-byte endpoint key.")
    return key


def format_key_hex(key):
    if len(key) != 32:
        raise ValueError("Endpoint key must be 32 bytes.")
    return key.hex()


def parse_key_text(text):
    import base64

    cleaned = "".join(text.split()).replace("-", "")
    if not cleaned:
        raise ValueError("Enter a 64-character hex key or choose a key file.")
    if len(cleaned) == 64:
        try:
            key = bytes.fromhex(cleaned)
            if len(key) == 32:
                return key
        except ValueError:
            pass
    try:
        raw = base64.b64decode(cleaned, validate=True)
        if len(raw) == 32:
            return raw
    except (ValueError, OSError):
        pass
    raise ValueError("Enter a valid 64-character hex key (32 bytes).")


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


class LiveInput:
    def __init__(self, connection, device, events):
        self.connection = connection
        self.device = device
        self.events = events
        self.stopped = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stopped.set()

    def _run(self):
        mid = os.urandom(16)
        turn = None
        sent = 0
        outcome = "stopped"
        overflow = False
        shared = None
        try:
            import sounddevice

            if self.stopped.is_set():
                return
            with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                            device=self.device, blocksize=LIVE_FRAMES) as mic:
                if self.stopped.is_set():
                    return
                self.connection.send_live(mid, LIVE_START)
                turn = LiveTurn(self.connection.session.sid, mid, self.connection.role,
                                self.connection.peer, self.connection.role)
                self.events.put((self, "started", None))
                shared = self.connection.begin_live_share(mid)
                for _ in range(LIVE_BLOCK_LIMIT):
                    if self.stopped.is_set():
                        break
                    pcm, lost = mic.read(LIVE_FRAMES)
                    if self.stopped.is_set():
                        break
                    block = LIVE_PCM + bytes(pcm)
                    self.connection.send_live(mid, block)
                    sent += 1
                    overflow |= lost
                    if shared and not self.connection.send_shared_live(shared, mid, block):
                        self.connection.send_shared_live(shared, mid, LIVE_END)
                        shared = None
                if sent == LIVE_BLOCK_LIMIT:
                    outcome = "limit_reached"
        except Exception as error:
            outcome = "interrupted"
            if not self.stopped.is_set() and not self.connection.cancelled.is_set():
                self.events.put((self, "error", str(error)))
        finally:
            if turn:
                if self.connection.cancelled.is_set():
                    outcome = "interrupted"
                else:
                    try:
                        self.connection.send_live(mid, LIVE_END)
                        if shared:
                            self.connection.send_shared_live(shared, mid, LIVE_END)
                    except OSError:
                        outcome = "interrupted"
                report = turn.finish(outcome, sent, sent * LIVE_FRAMES / RATE)
                self.events.put((self, "live_report", report))
            if overflow and not self.connection.cancelled.is_set():
                self.events.put((self, "warning", "The microphone reported dropped samples."))
            self.events.put((self, "finished", None))


class LiveOutput:
    def __init__(self, sid, sender, receiver, mid, events, device_lock):
        self.mid = mid
        self.turn = LiveTurn(sid, mid, sender, receiver, receiver)
        self.events = events
        self.device_lock = device_lock
        self.blocks = queue.Queue(maxsize=8)
        self.ending = threading.Event()
        self.remote_end = threading.Event()
        self.cancelled = threading.Event()
        self.meter_lock = threading.Lock()
        self.received = 0
        self.overrun = False

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def add(self, pcm):
        with self.meter_lock:
            if self.ending.is_set():
                return
            self.received += 1
            try:
                self.blocks.put_nowait(pcm)
            except queue.Full:
                self.overrun = True
            if self.received >= LIVE_BLOCK_LIMIT:
                self.ending.set()

    def finish(self):
        self.remote_end.set()
        self.ending.set()

    def stop(self):
        self.cancelled.set()
        self.ending.set()

    def _run(self):
        played = 0
        outcome = "timed_out"
        try:
            import sounddevice

            with self.device_lock:
                if self.cancelled.is_set():
                    return
                with sounddevice.RawOutputStream(samplerate=RATE, channels=1, dtype="int16",
                                                 blocksize=LIVE_FRAMES) as speaker:
                    deadline = time.monotonic() + 3
                    while not self.cancelled.is_set():
                        try:
                            block = self.blocks.get(timeout=.1)
                        except queue.Empty:
                            if self.ending.is_set() or time.monotonic() >= deadline:
                                break
                            continue
                        if not self.cancelled.is_set():
                            speaker.write(block)
                            played += 1
                            deadline = time.monotonic() + 3
        except Exception as error:
            outcome = "audio_error"
            if not self.cancelled.is_set():
                self.events.put((self, "error", str(error)))
        finally:
            with self.meter_lock:
                self.ending.set()
                received = self.received
            if self.cancelled.is_set():
                outcome = "interrupted"
            elif outcome != "audio_error":
                if self.remote_end.is_set():
                    outcome = "complete"
                elif received >= LIVE_BLOCK_LIMIT:
                    outcome = "limit_reached"
            report = self.turn.finish(outcome, received, received * LIVE_FRAMES / RATE, played)
            self.events.put((self, "live_report", report))
            if self.overrun and not self.cancelled.is_set():
                self.events.put((self, "warning", "Live audio dropped packets to keep playback current."))
            self.events.put((self, "finished", None))


def _subnet_broadcast(ip_text):
    parts = (ip_text or "").strip().split(".")
    if len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts):
        if parts[0] != "127":
            return f"{parts[0]}.{parts[1]}.{parts[2]}.255"
    return None


def discover_relay(port, peer_host=None, timeout=0.35, discovery_port=DISCOVERY_PORT):
    """Broadcast a quick UDP probe on the local Wi-Fi to detect an active VoiceLink relay M."""
    probe = f"{DISCOVERY_PROBE_PREFIX.decode('ascii')}{port}".encode("ascii")
    targets = []
    is_loopback = (peer_host or "").strip().lower() in ("127.0.0.1", "localhost")
    if is_loopback:
        targets.append(("127.0.0.1", discovery_port))
    targets.append(("255.255.255.255", discovery_port))
    for candidate in (_subnet_broadcast(peer_host), _subnet_broadcast(get_local_ipv4())):
        if candidate and (candidate, discovery_port) not in targets:
            targets.append((candidate, discovery_port))

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        deadline = time.monotonic() + max(0.1, timeout)
        halfway = time.monotonic() + max(0.05, timeout / 2)
        sent_second = False

        def send_probes():
            for target in targets:
                try:
                    sock.sendto(probe, target)
                except OSError:
                    pass

        send_probes()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            if not sent_second and time.monotonic() >= halfway:
                send_probes()
                sent_second = True
            sock.settimeout(min(remaining, 0.08))
            try:
                data, addr = sock.recvfrom(256)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                return None
            if data.startswith(DISCOVERY_REPLY_PREFIX):
                raw_port = data[len(DISCOVERY_REPLY_PREFIX):].strip()
                try:
                    reply_port = int(raw_port)
                except ValueError:
                    continue
                if 1 <= reply_port <= 65535:
                    return addr[0], reply_port
    finally:
        sock.close()


class EndpointConnection:
    """An independent TCP/crypto session with cancellation and serialized writes."""

    def __init__(self, address, role, key, events, unauthenticated=False,
                 discover_relay_enabled=True, discovery_port=DISCOVERY_PORT):
        self.address = address
        self.role = role
        self.peer = "B" if role == "A" else "A"
        self._key = key
        self.unauthenticated = unauthenticated
        self.discover_relay_enabled = discover_relay_enabled
        self.discovery_port = discovery_port
        self.events = events
        self.session = None
        self.socket = None
        self.transport_mode = None
        self.connected_address = None
        self.cancelled = threading.Event()
        self._socket_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._invite_lock = threading.Lock()
        self._listener_invite = None

    def start(self):
        threading.Thread(target=self._listen, daemon=True).start()

    def _emit(self, kind, *data):
        self.events.put((self, kind, data))

    def _try_discovered_relay(self, timeout=0.35):
        if not self.discover_relay_enabled or self.cancelled.is_set():
            return None
        host, port = self.address
        found = discover_relay(port, peer_host=host, timeout=timeout, discovery_port=self.discovery_port)
        if not found or self.cancelled.is_set():
            return None
        try:
            sock = socket.create_connection(found, timeout=5)
            self.transport_mode = "relay"
            self.connected_address = found
            return sock
        except OSError:
            return None

    def _establish_socket(self, pairing_timeout=30):
        host, port = self.address
        sock = self._try_discovered_relay(timeout=0.35)
        if sock is not None:
            return sock
        if self.cancelled.is_set():
            return None

        deadline = time.monotonic() + pairing_timeout
        if self.role == "B":
            # If the target address is already listening (e.g. an explicit relay IP), connect to it.
            try:
                sock = socket.create_connection((host, port), timeout=0.4)
                self.transport_mode = "relay"
                self.connected_address = (host, port)
                return sock
            except OSError:
                pass
            if self.cancelled.is_set():
                return None

            bind_host = "127.0.0.1" if host.strip().lower() in ("127.0.0.1", "localhost") else "0.0.0.0"
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                server.bind((bind_host, port))
                server.listen(1)
            except OSError:
                server.close()
                relay_sock = self._try_discovered_relay(timeout=0.35)
                if relay_sock is not None:
                    return relay_sock
                sock = socket.create_connection((host, port), timeout=5)
                self.transport_mode = "relay"
                self.connected_address = (host, port)
                return sock

            try:
                next_probe = time.monotonic() + 1.0
                while not self.cancelled.is_set():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Timed out waiting for peer A to connect.")
                    ready, _, _ = select.select([server], [], [], min(0.25, remaining))
                    if server in ready:
                        client, peer_addr = server.accept()
                        self.transport_mode = "direct"
                        self.connected_address = peer_addr
                        return client
                    if self.discover_relay_enabled and time.monotonic() >= next_probe:
                        next_probe = time.monotonic() + 1.2
                        relay_sock = self._try_discovered_relay(timeout=0.15)
                        if relay_sock is not None:
                            return relay_sock
                return None
            finally:
                server.close()

        # Role A: connect directly to peer B's IP, retrying while waiting for B (or M on Wi-Fi).
        next_probe = time.monotonic() + 0.8
        while not self.cancelled.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Could not reach peer at {host}:{port}.")
            try:
                sock = socket.create_connection((host, port), timeout=min(1.0, remaining))
                self.transport_mode = "direct"
                self.connected_address = (host, port)
                return sock
            except OSError:
                if self.cancelled.is_set():
                    return None
                if self.discover_relay_enabled and time.monotonic() >= next_probe:
                    next_probe = time.monotonic() + 1.2
                    relay_sock = self._try_discovered_relay(timeout=0.15)
                    if relay_sock is not None:
                        return relay_sock
                self.cancelled.wait(0.2)
        return None

    def _listen(self):
        greeted = False
        try:
            sock = self._establish_socket()
            if sock is None:
                return
            with self._socket_lock:
                if self.cancelled.is_set():
                    close_socket(sock)
                    return
                self.socket = sock
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(35)
            if self.unauthenticated:
                self.session = handshake_unauthenticated(sock, self.role.encode())
            else:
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
                elif kind == b"L":
                    self._emit("live", mid, body)
                elif kind == b"C":
                    self._emit("share_notice", mid, body)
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
            return self._send_record(kind, mid, payload)

    def _send_record(self, kind, mid, payload):
        sock = self.socket
        if sock is None or self.cancelled.is_set():
            raise ConnectionError("The connection closed before the record was sent.")
        record, stats = self.session.seal(kind, mid, payload)
        send_frame(sock, record)
        return len(record), stats

    def set_listener_invite(self, invite):
        if self.role != "A":
            raise ValueError("Choose the listener on endpoint A.")
        if invite and invite.key == self._key:
            raise ValueError("Use a distinct listener invite and endpoint key.")
        with self._invite_lock:
            self._listener_invite = invite

    def begin_live_share(self, mid):
        with self._invite_lock:
            invite = self._listener_invite
        if self.role != "A" or invite is None:
            return None
        shared = invite, Session(invite.key, os.urandom(16), b"A", self.session.private_key, invite.public_key)
        return shared if self.send_shared_live(shared, mid, LIVE_START) else None

    def send_shared_live(self, shared, mid, body):
        if self.role != "A":
            return False
        invite, session = shared
        with self._write_lock:
            if body != LIVE_END:
                with self._invite_lock:
                    if self._listener_invite is not invite:
                        return False
            sock = self.socket
            if sock is None or self.cancelled.is_set():
                raise ConnectionError("The connection closed before shared audio could be sent.")
            record, _ = session.seal(b"L", mid, body)
            if body in (LIVE_START, LIVE_END):
                self._send_record(b"C", mid, SHARE_STARTED if body == LIVE_START else SHARE_ENDED)
            send_frame(sock, LISTENER_PREFIX + record)
            return True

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

    def send_live(self, mid, body):
        try:
            self._send(b"L", mid, body)
        except OSError as error:
            if not self.cancelled.is_set():
                self._emit("offline", str(error))
            self._close()
            raise

    def _close(self):
        with self._socket_lock:
            if self.socket is not None:
                close_socket(self.socket)
                self.socket = None

    def disconnect(self):
        self.cancelled.set()
        self._close()
