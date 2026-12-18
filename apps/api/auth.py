from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import re
import secrets
import uuid

SESSION_COOKIE = "zhijing_session"
SESSION_TTL = timedelta(days=7)
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_DUMMY_HASH = None


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def cookie_secure() -> bool:
    return os.getenv("ZHIJING_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes"}


def new_user_id() -> str:
    return f"usr_{uuid.uuid4().hex}"


def normalize_username(raw: str) -> str:
    username = raw.strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError("用户名须为 3–32 位小写字母、数字、下划线或短横线，且以字母或数字开头")
    return username


def normalize_display_name(raw: str | None, fallback: str) -> str:
    if raw is None:
        return fallback
    name = raw.strip()
    if not name:
        return fallback
    if len(name) > 32:
        raise ValueError("昵称长度不能超过 32 个字符")
    return name


def validate_password(password: str) -> str:
    if len(password) < 6 or len(password) > 128:
        raise ValueError("密码长度须为 6–128 位")
    return password


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_str, r_str, p_str, salt_hex, hash_hex = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_str),
            r=int(r_str),
            p=int(p_str),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def dummy_verify(password: str) -> None:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("zhijing-dummy-password-for-timing")
    verify_password(password, _DUMMY_HASH)


def new_session_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
