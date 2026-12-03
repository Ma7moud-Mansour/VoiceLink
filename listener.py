"""Separate recipient credentials for microphone audio shared explicitly by A."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import rsa

from voice_protocol import (
    HEADER, LIVE_BYTES, LIVE_START, MAGIC, RECORD_OVERHEAD, RSA_BITS, RSA_BYTES, RSA_EXPONENT, Session,
)

INVITE_MAGIC = b"VLI1"
INVITE_BYTES = len(INVITE_MAGIC) + 32 + RSA_BYTES


@dataclass(frozen=True)
class ListenerInvite:
    key: bytes = field(repr=False)
    public_key: rsa.RSAPublicKey = field(repr=False)

    @classmethod
    def from_file(cls, path):
        with Path(path).open("rb") as source:
            raw = source.read(INVITE_BYTES + 1)
        if len(raw) != INVITE_BYTES or not raw.startswith(INVITE_MAGIC):
            raise ValueError("Choose a VoiceLink listener invite (.vli).")
        modulus = int.from_bytes(raw[-RSA_BYTES:], "big")
        if modulus.bit_length() != RSA_BITS:
            raise ValueError("The listener invite has an invalid RSA key.")
        return cls(raw[len(INVITE_MAGIC):-RSA_BYTES], rsa.RSAPublicNumbers(RSA_EXPONENT, modulus).public_key())


class InvitedListener:
    def __init__(self, invite, private_key):
        self.invite = invite
        self._private_key = private_key
        self._sessions = {}

    @classmethod
    def create(cls, path):
        private = rsa.generate_private_key(public_exponent=RSA_EXPONENT, key_size=RSA_BITS)
        key = os.urandom(32)
        public = private.public_key()
        modulus = public.public_numbers().n.to_bytes(RSA_BYTES, "big")
        with open(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as output:
            output.write(INVITE_MAGIC + key + modulus)
        return cls(ListenerInvite(key, public), private)

    def open(self, record):
        if not RECORD_OVERHEAD < len(record) <= RECORD_OVERHEAD + LIVE_BYTES + 1:
            raise ValueError("Invalid shared audio frame size.")
        magic, sid, direction, kind, _, _ = HEADER.unpack_from(record)
        if (magic, direction, kind) != (MAGIC, b"A", b"L"):
            raise ValueError("Expected live audio addressed by A to this listener.")
        receiver = self._sessions.get(sid)
        if receiver is None:
            receiver = Session(self.invite.key, sid, b"B", self._private_key, self.invite.public_key)
            _, mid, body, _ = receiver.open(record)
            if body != LIVE_START:
                raise ValueError("Shared audio arrived before its verified start.")
            self._sessions[sid] = receiver
        else:
            _, mid, body, _ = receiver.open(record)
        return sid, mid, body
