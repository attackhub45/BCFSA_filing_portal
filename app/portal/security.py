"""Password hashing and temporary passwords (standard library only)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Tuple

ITERATIONS = 310_000  # PBKDF2-HMAC-SHA256 work factor (OWASP guidance)
PASSWORD_MIN_LENGTH = 12
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"


def hash_password(password: str, salt: str = "") -> Tuple[str, str]:
    """Return (salt, hash). Pass an existing salt to verify."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), ITERATIONS)
    return salt, digest.hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    _, candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, expected_hash)


def temporary_password(length: int = 14) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))
