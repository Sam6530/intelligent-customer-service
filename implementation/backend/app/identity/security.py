"""V0 credentials. B can seed User(password_hash=hash_password(password), ...).

Storage: scrypt-v1$<32 hex salt>$<64 hex key> (107 ASCII characters).
The format version pins all work factors; never take them from stored input.
"""
import hashlib
import secrets


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=32768, r=8, p=3,
        dklen=32, maxmem=64 * 1024 * 1024,
    )


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    return f"scrypt-v1${salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    # Unknown accounts also incur one derivation.
    salt, expected = bytes(16), b""
    if stored and len(stored) == 107:
        parts = stored.split("$")
        if len(parts) == 3 and parts[0] == "scrypt-v1":
            try:
                raw_salt, key = bytes.fromhex(parts[1]), bytes.fromhex(parts[2])
                if len(raw_salt) == 16 and len(key) == 32:
                    salt, expected = raw_salt, key
            except ValueError:
                pass
    actual = _derive(password, salt)
    return secrets.compare_digest(actual, expected) and bool(password)


def new_token() -> str:
    return secrets.token_hex(32)


def session_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()
