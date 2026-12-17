"""Автентифікація: ключ API (X-API-Key) або сесія після входу (Authorization: Bearer).

Ключ передається в заголовку X-API-Key. У базі зберігається лише його
SHA-256-хеш: навіть якщо файл бази витече, ключів з нього не дістати.
Порівняння хешів — hmac.compare_digest (стійке до атак за часом).
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from . import config, db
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


def _key_by_hash(h):
    r = db.conn().execute("SELECT id, name, key_hash, prefix, active, rate_limit, month_start, is_admin FROM api_keys "
                          "WHERE key_hash=?", (h,)).fetchone()
    if r is None or not hmac.compare_digest(r["key_hash"], h) or not r["active"]:
        return None
    return dict(r)


def authenticate(headers) -> dict:
    """Повертає запис ключа або кидає 401.

    Приймає або X-API-Key, або Authorization: Bearer <токен сесії>.
    Сесія завжди належить ключу, тож дані й ліміт — ті самі, що в ключа.
    """
    bearer = headers.get("Authorization", "")
    if bearer.startswith("Bearer "):
        token_hash = hash_key(bearer[7:].strip())
        now = _now()
        r = db.conn().execute("SELECT key_id FROM sessions WHERE token_hash=? AND expires_at > ?",
                              (token_hash, now)).fetchone()
        key = r and db.conn().execute("SELECT key_hash FROM api_keys WHERE id=?", (r["key_id"],)).fetchone()
        key = key and _key_by_hash(key["key_hash"])
        if key is None:
            raise ApiError(401, "session expired or invalid: log in again")
        key["session_hash"] = token_hash
        return key
    raw = headers.get("X-API-Key", "")
    if not raw:
        raise ApiError(401, "missing credentials: send X-API-Key or Authorization: Bearer <session>")
    key = _key_by_hash(hash_key(raw))
    if key is None:
        raise ApiError(401, "invalid or revoked API key")
    return key


# ---------- паролі ----------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, config.PBKDF2_ITER)
    return f"pbkdf2_sha256${config.PBKDF2_ITER}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt, dk = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iters))
    except ValueError:
        return False
    return hmac.compare_digest(calc.hex(), dk)


# Фіктивний хеш: для неіснуючого логіну все одно рахуємо PBKDF2,
# щоб час відповіді не видавав, чи існує акаунт.
_DUMMY_HASH = None


def dummy_hash():
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_hex(16))
    return _DUMMY_HASH


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_session(key_id: int) -> tuple:
    token = "ses_" + secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=config.SESSION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.conn() as c:
        c.execute("DELETE FROM sessions WHERE expires_at <= ?", (_now(),))
        c.execute("INSERT INTO sessions (key_id, token_hash, expires_at) VALUES (?, ?, ?)",
                  (key_id, hash_key(token), expires))
    return token, expires
