"""Explicit two-party VoiceLink TCP relay. Run on laptop M."""
import argparse
import socket
import threading
import time
from voice_protocol import read_frame, send_frame


def close_socket(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    sock.close()


def serve_pair(left, right, observe=print):
    def forward(source, destination, name):
        try:
            while True:
                data = read_frame(source)
                send_frame(destination, data)
                observe(f"{time.strftime('%H:%M:%S')} {name} {len(data)} bytes | tail {data[-8:].hex()}")
        except (ValueError, OSError, EOFError):
            close_socket(source)
            close_socket(destination)
    worker = threading.Thread(target=forward, args=(left,right,"1 -> 2"), daemon=True)
    worker.start()
    forward(right,left,"2 -> 1")
    worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4180)
    args = parser.parse_args()
    with socket.create_server((args.host,args.port)) as server:
        print(f"Listening on {args.host}:{args.port}. Waiting for both laptops.",flush=True)
        while True:
            first, _ = server.accept()
            second, _ = server.accept()
            serve_pair(first, second)
