"""Explicit two-party VoiceLink TCP relay. Run on laptop M."""
import argparse
import select
import socket
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from evidence import FIELDS, event
from voice_protocol import (
    GCM_TAG_BYTES, HEADER, HELLO_BYTES, HMAC_BYTES, LISTENER_PREFIX, LIVE_BYTES, MAGIC, NONCE_BYTES,
    RECORD_OVERHEAD, RSA_BYTES, read_frame, send_frame,
)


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


def serve_pair(left, right, observe=print, evidence=None, on_frame=None, on_shared=None):
    observer_lock = threading.Lock()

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
                send_frame(destination, data)
                row = None
                label = "Unknown"
                tail = ""
                if len(data) >= RECORD_OVERHEAD:
                    magic, sid, sender, kind, _, mid = HEADER.unpack_from(data)
                    if magic == MAGIC and sender == role.encode() and kind in (b"V", b"K", b"L", b"C"):
                        label = {b"V": "Voice", b"K": "ACK", b"L": "Live", b"C": "Share notice"}[kind]
                        if kind in (b"V", b"K"):
                            row = event(sid, mid, role if kind == b"V" else peer, "M",
                                        "voice forwarded" if kind == b"V" else "ack forwarded",
                                        frame_bytes=len(data) + 4)
                        cipher_end = len(data) - HMAC_BYTES - GCM_TAG_BYTES
                        cipher_start = HEADER.size + RSA_BYTES + NONCE_BYTES
                        tail = data[max(cipher_start, cipher_end - 8):cipher_end].hex()
                utc = row[0] if row else datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                with observer_lock:
                    if observe:
                        observe(f"{time.strftime('%H:%M:%S')} {role} -> {peer} {label} {len(data)} bytes | tail {tail}")
                    if evidence and row:
                        evidence(row)
                    if on_frame:
                        on_frame(RelayFrame(utc, role, peer, label, len(data) + 4, tail))
        except (ValueError, OSError, EOFError):
            close_socket(source)
            close_socket(destination)
    worker = threading.Thread(target=forward, args=(left, right, "A", "B"), daemon=True)
    worker.start()
    forward(right, left, "B", "A")
    worker.join()


def accept_pair(server, pairing_timeout=30, stop=None):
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
                if len(greeting) != HELLO_BYTES or not greeting.startswith((b"A" + MAGIC, b"B" + MAGIC)):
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
            if first_greeting[:1] == greeting[:1]:
                close_socket(client)
                continue
            pending = None
            try:
                first.settimeout(5)
                client.settimeout(5)
                send_frame(first, greeting)
                send_frame(client, first_greeting)
                first.settimeout(None)
                client.settimeout(None)
            except OSError:
                close_socket(first)
                close_socket(client)
                continue
            return (first, client) if first_greeting[:1] == b"A" else (client, first)
    finally:
        if pending:
            close_socket(pending[0])


if __name__ == "__main__":
    import base64
    import csv
    import json
    from contextlib import ExitStack
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4180)
    parser.add_argument("--evidence", type=Path, help="Write relay evidence to a new CSV")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    with ExitStack() as stack:
        server = stack.enter_context(socket.create_server((args.host, args.port)))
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
        if args.json:
            host, port = server.getsockname()[:2]
            print(json.dumps({"type": "listening", "host": host, "port": port}), flush=True)

            def on_frame(frame):
                print(json.dumps({"type": "frame", **asdict(frame)}), flush=True)

            def on_shared(record):
                protected = base64.b64encode(record).decode("ascii")
                print(json.dumps({"type": "shared_audio", "record": protected}), flush=True)
        else:
            on_frame = None
            on_shared = None
            observer = lambda line: print(line, flush=True)
            print(f"Listening on {args.host}:{args.port}. Waiting for both laptops.", flush=True)
        while True:
            peers = accept_pair(server)
            if args.json:
                print(json.dumps({"type": "paired"}), flush=True)
            serve_pair(*peers, observe=observer, evidence=record if writer or args.json else None,
                       on_frame=on_frame, on_shared=on_shared)
            if args.json:
                print(json.dumps({"type": "unpaired"}), flush=True)
