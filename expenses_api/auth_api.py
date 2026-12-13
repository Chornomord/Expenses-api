"""Вхід за логіном і паролем.

Логін і пароль прив'язуються до вже виданого ключа API: власник ключа
один раз задає їх (PUT /v1/auth/credentials з X-API-Key), а далі входить
без ключа (POST /v1/auth/login) і отримує токен сесії.

Неправильний пароль і неіснуючий логін дають ОДНАКОВУ відповідь
(401 "invalid username or password") за приблизно однаковий час, тож
з відповіді не можна дізнатися, чи існує акаунт. Спроби входу
обмежені для кожної IP-адреси (429).
"""
import re
import secrets
import sqlite3

from . import auth, config, crypto, db, ratelimit
from .server import ApiError, router

USERNAME = re.compile(r"^\S{1,64}$")   # будь-які символи без пробілів, від 1
LOGIN_FAILED = "invalid username or password"


@router.add("POST", "/v1/auth/login", public=True, kind="auth",
            summary="Вхід {username, password} → токен сесії для Authorization: Bearer")
def login(req):
    ok, _, retry = ratelimit.check(("login", req.ip), config.LOGIN_ATTEMPTS_PER_MIN)
    if not ok:
        raise ApiError(429, "too many login attempts", retry_after_s=retry)
    body = req.json()
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    row = None
    if username and password:
        row = db.conn().execute(
            "SELECT c.key_id, c.username, c.pw_hash, k.name, k.active FROM credentials c "
            "JOIN api_keys k ON k.id = c.key_id WHERE c.username_idx = ?",
            (crypto.blind_index(username),)).fetchone()
    stored = row["pw_hash"] if row else auth.dummy_hash()
    valid = auth.verify_password(password, stored)   # рахуємо завжди — однаковий час
    if not (row and valid and row["active"]):
        raise ApiError(401, LOGIN_FAILED)
    token, expires = auth.create_session(row["key_id"])
    return 200, {"token": token, "expires_at": expires, "username": crypto.decrypt(row["username"], "username"),
                 "name": row["name"]}


@router.add("POST", "/v1/auth/register", public=True, kind="auth",
            summary="Реєстрація {username, password, name?} → новий окремий акаунт і токен сесії")
def register(req):
    ok, _, retry = ratelimit.check(("register", req.ip), config.REGISTER_PER_MIN)
    if not ok:
        raise ApiError(429, "too many registrations", retry_after_s=retry)
    body = req.json()
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    name = " ".join(str(body.get("name") or username).split())[:60]
    check_credentials(username, password)
    # новий акаунт = новий ключ API; сам ключ нікому не показуємо — вхід лише за логіном
    key = auth.PREFIX + secrets.token_urlsafe(24)
    try:
        with db.conn() as c:   # одна транзакція: або ключ і логін разом, або нічого
            key_id = c.execute("INSERT INTO api_keys (name, key_hash, prefix, rate_limit) VALUES (?, ?, ?, 60)",
                               (name, auth.hash_key(key), key[:10])).lastrowid
            c.execute("INSERT INTO credentials (key_id, username, username_idx, pw_hash) VALUES (?, ?, ?, ?)",
                      (key_id, crypto.encrypt(username, "username"), crypto.blind_index(username),
                       auth.hash_password(password)))
    except sqlite3.IntegrityError:
        raise ApiError(409, "username is already taken")
    token, expires = auth.create_session(key_id)
    return 201, {"token": token, "expires_at": expires, "username": username, "name": name}


def check_credentials(username, password):
    if not USERNAME.match(username):
        raise ApiError(400, "username: 1..64 characters without spaces")
    if not 4 <= len(password) <= 128:
        raise ApiError(400, "password: 4..128 characters")


@router.add("POST", "/v1/auth/logout", summary="Завершити поточну сесію")
def logout(req):
    if "session_hash" in req.key:
        with db.conn() as c:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (req.key["session_hash"],))
    return 204, None


@router.add("PUT", "/v1/auth/credentials",
            summary="Задати/змінити логін і пароль для цього ключа {username, password}")
def set_credentials(req):
    body = req.json()
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    check_credentials(username, password)
    try:
        with db.conn() as c:
            c.execute("INSERT INTO credentials (key_id, username, username_idx, pw_hash) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(key_id) DO UPDATE SET username=excluded.username, "
                      "username_idx=excluded.username_idx, pw_hash=excluded.pw_hash, "
                      "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')",
                      (req.key_id, crypto.encrypt(username, "username"), crypto.blind_index(username),
                       auth.hash_password(password)))
            # новий пароль — усі старі сесії цього ключа недійсні
            c.execute("DELETE FROM sessions WHERE key_id=?", (req.key_id,))
    except sqlite3.IntegrityError:
        raise ApiError(409, "username is already taken")
    return 200, {"username": username}
