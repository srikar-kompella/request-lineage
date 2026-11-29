"""Content tier: blobs encrypted per tenant with AES-256-GCM, addressed by content id.

Key: 32 random bytes per tenant in <run>/keys/<tenant>.key, created on first use.
Destroying the key file makes every blob of that tenant unreadable (P3).
Content id: content-addressed within a tenant, the first 32 hex of
SHA-256("tenant|" + SHA-256 of the plaintext). Identical plaintext of one tenant is
stored once, whichever requests, elements or tiers reference it. Erasure therefore
deletes a blob only when no surviving record references it (inject/erasure.py).
Nonce: first 12 bytes of HMAC-SHA256(key, content id). Equal nonces occur only for
equal plaintext under one key, and the bytes are deterministic so re-runs rewrite
identical blobs.
Blob file: nonce || ciphertext-with-tag. AAD: "tenant|content id".
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from common.util import sha256_hex

URI_SCHEME = "lineage-content://"


def content_address(tenant: str, plaintext_sha256: str) -> str:
    """The content id used by the processor."""
    return sha256_hex(f"{tenant}|{plaintext_sha256}")[:32]


def content_id(tenant: str, arm: str, request_id: str, element: str, index: int) -> str:
    """Superseded per-request id, kept so callers do not break; the processor uses content_address."""
    return sha256_hex(f"{tenant}|{arm}|{request_id}|{element}|{index}")[:32]


def uri(tenant: str, cid: str) -> str:
    return f"{URI_SCHEME}{tenant}/{cid}"


def key_path(keys_dir: Path, tenant: str) -> Path:
    return Path(keys_dir) / f"{tenant}.key"


def tenant_key(keys_dir: Path, tenant: str, create: bool = True) -> bytes | None:
    """The tenant's key. Created with an exclusive open (no hard links, which some volumes
    lack), so two concurrent creators cannot end up with different keys; a reader that
    catches the file mid-write waits for all 32 bytes."""
    p = key_path(keys_dir, tenant)
    if not p.exists():
        if not create:
            return None
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as fh:
                fh.write(os.urandom(32))
                fh.flush()
                os.fsync(fh.fileno())
    for _ in range(200):
        k = p.read_bytes()
        if len(k) == 32:
            return k
        time.sleep(0.01)
    raise RuntimeError(f"key file for tenant {tenant} is not 32 bytes")


def blob_path(content_dir: Path, tenant: str, cid: str) -> Path:
    return Path(content_dir) / tenant / f"{cid}.bin"


def put(content_dir: Path, keys_dir: Path, tenant: str, cid: str, plaintext: bytes) -> int:
    """Encrypt and store; returns the blob size in bytes. Idempotent."""
    p = blob_path(content_dir, tenant, cid)
    if p.exists():
        return p.stat().st_size
    key = tenant_key(keys_dir, tenant)
    nonce = hmac.new(key, cid.encode(), hashlib.sha256).digest()[:12]
    blob = nonce + AESGCM(key).encrypt(nonce, plaintext, f"{tenant}|{cid}".encode())
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, p)
    return len(blob)


def get(content_dir: Path, keys_dir: Path, tenant: str, cid: str) -> tuple[bytes | None, str]:
    """Returns (plaintext or None, status) with status in ok, missing_blob, no_key, bad_tag."""
    p = blob_path(content_dir, tenant, cid)
    if not p.exists():
        return None, "missing_blob"
    key = tenant_key(keys_dir, tenant, create=False)
    if key is None:
        return None, "no_key"
    blob = p.read_bytes()
    try:
        return AESGCM(key).decrypt(blob[:12], blob[12:], f"{tenant}|{cid}".encode()), "ok"
    except InvalidTag:
        return None, "bad_tag"
