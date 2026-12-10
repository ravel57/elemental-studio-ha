"""Sealed datagrams: encrypted and signed with a shared 32-byte key (the remote, the boards of a
group). The same bytes as the firmware (elemental_core/net_input.h: seal / unseal):

    magic (4) | nonce (12, random, never twice) | ChaCha20(enc key, nonce, block 1)(plain) | tag (16)
    tag = HMAC-SHA256(mac key, everything before it)[:16]
    enc key = HMAC-SHA256(key, "elemental/enc"), mac key = HMAC-SHA256(key, "elemental/mac")

Encrypt, then sign: a datagram whose tag does not match is never decrypted. ChaCha20 is RFC 8439
in plain Python (no dependency) - datagrams are a few hundred bytes.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import struct
from typing import Optional

NONCE, TAG = 12, 16
OVERHEAD = 4 + NONCE + TAG
_M = 0xFFFFFFFF


def _rol(x: int, n: int) -> int:
    return ((x << n) & _M) | (x >> (32 - n))


def _block(state: list) -> bytes:
    x = list(state)

    def qr(a, b, c, d):
        x[a] = (x[a] + x[b]) & _M
        x[d] = _rol(x[d] ^ x[a], 16)
        x[c] = (x[c] + x[d]) & _M
        x[b] = _rol(x[b] ^ x[c], 12)
        x[a] = (x[a] + x[b]) & _M
        x[d] = _rol(x[d] ^ x[a], 8)
        x[c] = (x[c] + x[d]) & _M
        x[b] = _rol(x[b] ^ x[c], 7)

    for _ in range(10):
        qr(0, 4, 8, 12), qr(1, 5, 9, 13), qr(2, 6, 10, 14), qr(3, 7, 11, 15)
        qr(0, 5, 10, 15), qr(1, 6, 11, 12), qr(2, 7, 8, 13), qr(3, 4, 9, 14)
    return struct.pack("<16I", *((a + b) & _M for a, b in zip(x, state)))


def chacha20(key: bytes, nonce: bytes, counter: int, data: bytes) -> bytes:
    """RFC 8439: data XOR the key stream (blocks counted from `counter`)."""
    if len(key) != 32 or len(nonce) != NONCE:
        raise ValueError("chacha20: 32-byte key, 12-byte nonce")
    st = [0x61707865, 0x3320646E, 0x79622D32, 0x6B206574, *struct.unpack("<8I", key), counter & _M,
          *struct.unpack("<3I", nonce)]
    out = bytearray(data)
    for off in range(0, len(out), 64):
        ks = _block(st)
        st[12] = (st[12] + 1) & _M
        for i in range(min(64, len(out) - off)):
            out[off + i] ^= ks[i]
    return bytes(out)


def _keys(key: bytes):
    return (hmac.new(key, b"elemental/enc", hashlib.sha256).digest(),
            hmac.new(key, b"elemental/mac", hashlib.sha256).digest())


def seal(magic: bytes, key: bytes, plain: bytes, nonce: Optional[bytes] = None) -> bytes:
    """magic | nonce | ciphertext | tag; nonce: random unless given (tests)."""
    enc, mac = _keys(key)
    nonce = secrets.token_bytes(NONCE) if nonce is None else nonce
    body = magic + nonce + chacha20(enc, nonce, 1, plain)
    return body + hmac.new(mac, body, hashlib.sha256).digest()[:TAG]


def unseal(magic: bytes, key: bytes, data: bytes) -> Optional[bytes]:
    """The plain text of a sealed datagram; None: another magic, too short, another key or spoilt."""
    if len(data) < OVERHEAD or data[:4] != magic:
        return None
    enc, mac = _keys(key)
    body, tag = data[:-TAG], data[-TAG:]
    if not hmac.compare_digest(hmac.new(mac, body, hashlib.sha256).digest()[:TAG], tag):
        return None
    return chacha20(enc, body[4:4 + NONCE], 1, body[4 + NONCE:])
