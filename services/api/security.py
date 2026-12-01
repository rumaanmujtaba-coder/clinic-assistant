"""Password hashing (argon2id) and opaque session tokens."""

from __future__ import annotations

import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# argon2-cffi defaults (RFC 9106 low-memory profile): argon2id, t=3, m=64 MiB, p=4.
_hasher = PasswordHasher()
# Used to keep login timing similar when the username does not exist.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def token_sha256(token: str) -> str:
    """Only this hash is stored (auth_sessions.token_sha256); the token itself never is."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
