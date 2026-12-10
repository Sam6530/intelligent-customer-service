"""Password hashing, opaque credentials and identity configuration."""

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    cookie_name: str = "ics_session"
    cookie_secure: bool = False
    session_ttl_seconds: int = 8 * 60 * 60
    anonymous_ttl_seconds: int = 10 * 60

    def __post_init__(self):
        if min(self.session_ttl_seconds, self.anonymous_ttl_seconds) < 1:
            raise ValueError("会话期限必须为正数")

    @classmethod
    def from_env(cls):
        secure = os.getenv("IDENTITY_COOKIE_SECURE", "0")
        if secure not in {"0", "1"}:
            raise ValueError("IDENTITY_COOKIE_SECURE 只接受 0 或 1")
        return cls(
            cookie_secure=secure == "1",
            session_ttl_seconds=int(os.getenv("IDENTITY_SESSION_TTL_SECONDS", "28800")),
            anonymous_ttl_seconds=int(os.getenv("IDENTITY_ANONYMOUS_TTL_SECONDS", "600")),
        )


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_SCHEME = "scrypt-32768-8-3"


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=32768, r=8, p=3,
        dklen=32, maxmem=64 * 1024 * 1024,
    )


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return "$".join((_SCHEME, salt.hex(), _derive(password, salt).hex()))


def verify_password(password: str, encoded_hash: str | None) -> bool:
    # Unknown accounts also incur one password derivation.
    salt, expected, valid_format = bytes(16), bytes(32), False
    if encoded_hash:
        try:
            scheme, raw_salt, raw_digest = encoded_hash.split("$")
            candidate_salt, candidate_digest = bytes.fromhex(raw_salt), bytes.fromhex(raw_digest)
            if scheme == _SCHEME and len(candidate_salt) == 16 and len(candidate_digest) == 32:
                salt, expected, valid_format = candidate_salt, candidate_digest, True
        except ValueError:
            pass
    return hmac.compare_digest(_derive(password, salt), expected) and valid_format
