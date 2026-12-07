"""Автентифікація за ключем API.

Ключ передається в заголовку X-API-Key. У базі зберігається лише його
SHA-256-хеш: навіть якщо файл бази витече, ключів з нього не дістати.
Порівняння хешів — hmac.compare_digest (стійке до атак за часом).
"""
import hashlib
import hmac
import secrets

from . import db
from .server import ApiError

PREFIX = "exp_"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(name: str, rate_limit: int = 60) -> str:
    key = PREFIX + secrets.token_urlsafe(24)
    with db.conn() as c:
        c.execute("INSERT INTO api_keys (name, key_hash, prefix, rate_limit) VALUES (?, ?, ?, ?)",
                  (name, hash_key(key), key[:10], rate_limit))
    return key


def authenticate(headers) -> dict:
    """Повертає запис ключа або кидає 401."""
    key = headers.get("X-API-Key", "")
    if not key:
        raise ApiError(401, "missing API key: send it in the X-API-Key header")
    h = hash_key(key)
    r = db.conn().execute("SELECT id, name, key_hash, prefix, active, rate_limit FROM api_keys "
                          "WHERE key_hash=?", (h,)).fetchone()
    if r is None or not hmac.compare_digest(r["key_hash"], h) or not r["active"]:
        raise ApiError(401, "invalid or revoked API key")
    return dict(r)
