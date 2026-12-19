"""Authenticated encryption for model credentials. Never return decrypted values to clients."""
import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import HTTPException


def cipher():
    try:
        key = base64.b64decode(os.environ["ZHIJING_VAULT_KEY"], validate=True)
        if len(key) != 32:
            raise ValueError
        return AESGCM(key)
    except (KeyError, ValueError):
        raise HTTPException(503, "服务器未配置有效的模型加密密钥，请联系管理员") from None


def context(uid, pid, role, slot):
    return json.dumps(["zhijing:model:v1", uid, pid, role, slot["provider"], slot["model"]],
                      separators=(",", ":")).encode()


def seal(uid, pid, role, slot, key):
    nonce = os.urandom(12)
    payload = cipher().encrypt(nonce, key.encode(), context(uid, pid, role, slot))
    return base64.b64encode(nonce + payload).decode("ascii")


def unseal(uid, pid, role, slot):
    try:
        raw = base64.b64decode(slot["sealed"], validate=True)
        return cipher().decrypt(raw[:12], raw[12:], context(uid, pid, role, slot)).decode()
    except (KeyError, ValueError, TypeError, InvalidTag, HTTPException):
        return ""


def initialize_local_key(home):
    """Only the Windows local launcher uses DPAPI. Hosted deployments inject a key."""
    if os.name != "nt" or "ZHIJING_VAULT_KEY" in os.environ or os.getenv("DATABASE_URL"):
        return
    import win32crypt

    path = home / "model-key.dpapi"
    if not path.exists():
        wrapped = win32crypt.CryptProtectData(os.urandom(32), "Zhijing", None, None, None, 1)
        with path.open("xb") as f:
            f.write(wrapped)
    _, key = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)
    os.environ["ZHIJING_VAULT_KEY"] = base64.b64encode(key).decode("ascii")
