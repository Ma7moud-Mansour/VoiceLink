"""Endpoint A sends a known-good synthetic voice note and a fixed negative test."""
import argparse
import os
import socket
from pathlib import Path
from test_voicelink import tone
from voice_protocol import handshake, read_frame, send_frame

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("relay")
    parser.add_argument("key",type=Path)
    parser.add_argument("--port",type=int,default=4180)
    args=parser.parse_args()
    with socket.create_connection((args.relay,args.port),timeout=30) as sock:
        session=handshake(sock,b"A",args.key.read_bytes())
        sample=tone()
        mid=os.urandom(16)
        send_frame(sock,session.seal(b"V",mid,sample)[0])
        if session.open(read_frame(sock))[:3]!=(b"K",mid,b"verified"):
            raise RuntimeError("Missing acknowledgement of the control fixture")
        print("Control accepted and acknowledged.")
        fixture=session.seal(b"V",os.urandom(16),sample)[0]
        negative=fixture[:-1]+bytes([fixture[-1]^1])
        send_frame(sock,negative)
        sock.settimeout(3)
        try:
            read_frame(sock)
        except socket.timeout:
            print("No acknowledgement in three seconds. Check B for the rejection reason.")
        else:
            raise RuntimeError("Unexpected reply to the negative fixture")
