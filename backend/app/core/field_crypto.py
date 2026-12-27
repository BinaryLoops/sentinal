"""Authenticated encryption for small sensitive fields stored in the database (e.g. MFA secrets).

Encrypt-then-MAC with HKDF-SHA256 derived keys, HMAC-SHA256 counter-mode keystream and an
HMAC-SHA256 tag, using only the standard library. The master key comes from
``SENTINEL_FIELD_ENCRYPTION_KEY`` when set, otherwise it is derived from ``JWT_SECRET`` with
HKDF; rotating either key makes previously stored secrets unreadable, so configure
``SENTINEL_FIELD_ENCRYPTION_KEY`` explicitly in production and keep it stable.

This protects data at rest in database backups against casual exposure. It does not replace
disk-level encryption or a KMS/HSM.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

from app.core.config import get_settings

VERSION = "v1"
NONCE_BYTES = 16


def _master_key() -> bytes:
    settings = get_settings()
    override = (getattr(settings, "field_encryption_key", "") or "").strip()
    if override:
        return override.encode("utf-8")
    return settings.jwt_secret.encode("utf-8")


def _derive(label: bytes, length: int = 32) -> bytes:
    prk = hmac.new(b"sentinel-field-crypto-v1", _master_key(), hashlib.sha256).digest()
    out = b""
    counter = 1
    while len(out) < length:
        out += hmac.new(prk, label + bytes([counter]), hashlib.sha256).digest()
        counter += 1
    return out[:length]


def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
    stream = b""
    counter = 0
    while len(stream) < length:
        stream += hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return stream[:length]


def encrypt_value(plaintext: str) -> str:
    data = plaintext.encode("utf-8")
    nonce = os.urandom(NONCE_BYTES)
    enc_key = _derive(b"enc")
    mac_key = _derive(b"mac")
    stream = _keystream(enc_key, nonce, len(data))
    ciphertext = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, VERSION.encode() + nonce + ciphertext, hashlib.sha256).digest()
    return ".".join(
        [VERSION, base64.urlsafe_b64encode(nonce).decode(), base64.urlsafe_b64encode(ciphertext).decode(), base64.urlsafe_b64encode(tag).decode()]
    )


def decrypt_value(token: str) -> str:
    try:
        version, nonce_b64, ciphertext_b64, tag_b64 = token.split(".")
        if version != VERSION:
            raise ValueError("unsupported version")
        nonce = base64.urlsafe_b64decode(nonce_b64)
        ciphertext = base64.urlsafe_b64decode(ciphertext_b64)
        tag = base64.urlsafe_b64decode(tag_b64)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Malformed encrypted value") from exc
    mac_key = _derive(b"mac")
    expected = hmac.new(mac_key, VERSION.encode() + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Encrypted value failed integrity check")
    stream = _keystream(_derive(b"enc"), nonce, len(ciphertext))
    return bytes(a ^ b for a, b in zip(ciphertext, stream)).decode("utf-8")
