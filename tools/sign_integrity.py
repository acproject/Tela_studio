# -*- coding: utf-8 -*-
"""Generate RSA-2048 integrity signing keypair (if absent) and sign integrity_manifest.json."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from studio.core.context import STUDIO_VERSION
from studio.core.integrity_guard import (
    DER_SHA256_PREFIX,
    INTEGRITY_MANIFEST_SCHEMA,
    OFFICIAL_AUTHOR_INFO,
    PROTECTED_RELATIVE_PATHS,
    RSA_MODULUS_BYTES,
    RSA_PUBLIC_EXPONENT,
    build_manifest_canonical_bytes,
    compute_notice_sha256,
    compute_protected_file_sha256,
    verify_manifest_signature,
)

_SMALL_PRIMES: tuple[int, ...] = (
    3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73,
    79, 83, 89, 97, 101, 103, 107, 109, 113, 127, 131, 137, 139, 149, 151, 157,
    163, 167, 173, 179, 181, 191, 193, 197, 199, 211, 223, 227, 229, 233, 239,
    241, 251, 257, 263, 269, 271, 277, 281, 283, 293, 307, 311, 313, 317, 331,
    337, 347, 349, 353, 359, 367, 373, 379, 383, 389, 397, 401, 409, 419, 421,
    431, 433, 439, 443, 449, 457, 461, 463, 467, 479, 487, 491, 499, 503, 509,
    521, 523, 541, 547, 557, 563, 569, 571, 577, 587, 593, 599, 601, 607, 613,
    617, 619, 631, 641, 643, 647, 653, 659, 661, 673, 677, 683, 691, 701, 709,
    719, 727, 733, 739, 743, 751, 757, 761, 769, 773, 787, 797, 809, 811, 821,
    823, 827, 829, 839, 853, 857, 859, 863, 877, 881, 883, 887, 907, 911, 919,
    929, 937, 941, 947, 953, 967, 971, 977, 983, 991, 997,
)


def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    for sp in _SMALL_PRIMES:
        if n == sp:
            return True
        if n % sp == 0:
            return False

    d = n - 1
    s = 0
    while (d & 1) == 0:
        d >>= 1
        s += 1

    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x == 1 or x == n - 1:
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    """Generates a cryptographically random prime with top two bits and LSB set."""
    top_mask = (1 << (bits - 1)) | (1 << (bits - 2)) | 1
    while True:
        candidate = secrets.randbits(bits) | top_mask
        if (candidate - 1) % RSA_PUBLIC_EXPONENT == 0:
            continue
        if _is_probable_prime(candidate, rounds=40):
            return candidate


def generate_rsa2048_keypair() -> dict[str, Any]:
    """Generates a pure-stdlib RSA-2048 keypair suitable for PKCS#1 v1.5 signing."""
    e = RSA_PUBLIC_EXPONENT
    while True:
        p = _generate_prime(1024)
        q = _generate_prime(1024)
        if abs(p - q) <= (1 << 900):
            continue
        n = p * q
        if n.bit_length() != RSA_MODULUS_BYTES * 8:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue
        break
    return {
        "schema": "tela-studio-integrity-key-v1",
        "algorithm": "RSA-2048-PKCS1v15-SHA256",
        "e": e,
        "n_hex": f"{n:0512x}",
        "d_hex": f"{d:x}",
        "p_hex": f"{p:x}",
        "q_hex": f"{q:x}",
    }


def load_or_create_private_key(key_path: Path) -> dict[str, Any]:
    """Loads existing .keys/studio_integrity_private.json or creates and persists a new RSA-2048 keypair."""
    if key_path.is_file():
        data = json.loads(key_path.read_text(encoding="utf-8"))
        n = int(data["n_hex"], 16)
        e = int(data["e"])
        d = int(data["d_hex"], 16)
        p = int(data["p_hex"], 16)
        q = int(data["q_hex"], 16)
        if p * q != n or e != RSA_PUBLIC_EXPONENT or n.bit_length() != RSA_MODULUS_BYTES * 8:
            raise ValueError(f"Invalid RSA-2048 private key in {key_path}")
        if (e * d) % ((p - 1) * (q - 1)) != 1:
            raise ValueError(f"Mismatched RSA-2048 exponent in {key_path}")
        return data

    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_data = generate_rsa2048_keypair()
    tmp_path = key_path.with_name(f".{key_path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(key_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, key_path)
    return key_data


def _sync_public_modulus_in_guard(guard_path: Path, n_hex: str) -> bool:
    """Updates PUBLIC_MODULUS_N_HEX in studio/core/integrity_guard.py when needed."""
    src = guard_path.read_text(encoding="utf-8")
    pat = re.compile(r"^PUBLIC_MODULUS_N_HEX\s*=.*$", re.MULTILINE)
    if not pat.search(src):
        raise RuntimeError(f"Cannot locate PUBLIC_MODULUS_N_HEX assignment in {guard_path}")
    updated = pat.sub(rf'PUBLIC_MODULUS_N_HEX = "{n_hex}"', src, count=1)
    if updated == src:
        return False
    guard_path.write_text(updated, encoding="utf-8")
    return True


def sign_rsassa_pkcs1_v15_sha256(message_bytes: bytes, n_hex: str, d_hex: str) -> str:
    """Produces a 512-char hex RSASSA-PKCS1-v1_5 SHA-256 signature."""
    n = int(n_hex, 16)
    d = int(d_hex, 16)
    digest = hashlib.sha256(message_bytes).digest()
    tail = b"\x00" + DER_SHA256_PREFIX + digest
    ps_len = RSA_MODULUS_BYTES - 2 - len(tail)
    em = b"\x00\x01" + (b"\xff" * ps_len) + tail
    em_int = int.from_bytes(em, "big")
    sig_int = pow(em_int, d, n)
    return sig_int.to_bytes(RSA_MODULUS_BYTES, "big").hex()


def _read_live_studio_version(root: Path) -> str:
    app_py = root / "studio" / "app.py"
    if app_py.is_file():
        m = re.search(r'^STUDIO_VERSION\s*=\s*["\']([^"\']+)["\']', app_py.read_text(encoding="utf-8"), re.MULTILINE)
        if m:
            return m.group(1).strip()
    return STUDIO_VERSION


def sign_integrity_manifest(root_dir: Path | None = None) -> dict[str, Any]:
    """Synchronizes PUBLIC_MODULUS_N_HEX, hashes protected files, and writes studio/integrity_manifest.json."""
    root = Path(root_dir or ROOT_DIR).resolve()
    key_path = root / ".keys" / "studio_integrity_private.json"
    guard_path = root / "studio" / "core" / "integrity_guard.py"
    manifest_path = root / "studio" / "integrity_manifest.json"

    key_data = load_or_create_private_key(key_path)
    n_hex = key_data["n_hex"]
    d_hex = key_data["d_hex"]

    _sync_public_modulus_in_guard(guard_path, n_hex)

    files_map: dict[str, str] = {}
    for rel in PROTECTED_RELATIVE_PATHS:
        fp = root / rel
        if not fp.is_file():
            raise FileNotFoundError(f"Protected file missing during signing: {fp}")
        files_map[rel] = compute_protected_file_sha256(fp)

    ver = _read_live_studio_version(root)
    manifest: dict[str, Any] = {
        "schema": INTEGRITY_MANIFEST_SCHEMA,
        "version": ver,
        "author": OFFICIAL_AUTHOR_INFO["author"],
        "repo": OFFICIAL_AUTHOR_INFO["repo"],
        "notice_sha256": compute_notice_sha256(OFFICIAL_AUTHOR_INFO),
        "files": files_map,
    }
    canonical = build_manifest_canonical_bytes(manifest)
    manifest["signature_hex"] = sign_rsassa_pkcs1_v15_sha256(canonical, n_hex, d_hex)

    sig_ok, sig_err = verify_manifest_signature(manifest, public_n_hex=n_hex)
    if not sig_ok:
        raise RuntimeError(f"Self-check signature verification failed: {sig_err}")

    tmp_path = manifest_path.with_name(f".{manifest_path.name}.{os.getpid()}.tmp")
    tmp_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, manifest_path)
    return manifest


def main() -> int:
    manifest = sign_integrity_manifest(ROOT_DIR)
    key_path = ROOT_DIR / ".keys" / "studio_integrity_private.json"
    n_prefix = ""
    if key_path.is_file():
        n_prefix = json.loads(key_path.read_text(encoding="utf-8"))["n_hex"][:16]
    print(
        f"[integrity] Signed studio/integrity_manifest.json for v{manifest['version']} "
        f"({len(manifest['files'])} files, RSA-2048 modulus prefix={n_prefix}...)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
