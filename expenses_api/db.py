"""Робота з SQLite. Одне з'єднання на потік, схема створюється при старті."""
import sqlite3
import threading

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    key_hash    TEXT NOT NULL UNIQUE,      -- sha256(ключа), сам ключ не зберігаємо
    prefix      TEXT NOT NULL,             -- перші символи, щоб розрізняти ключі
    active      INTEGER NOT NULL DEFAULT 1,
    rate_limit  INTEGER NOT NULL DEFAULT 60, -- запитів за хвилину
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS credentials (
    key_id      INTEGER PRIMARY KEY REFERENCES api_keys(id),
    username    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash     TEXT NOT NULL,             -- pbkdf2_sha256$ітерації$сіль$хеш
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    key_id      INTEGER NOT NULL REFERENCES api_keys(id),
    token_hash  TEXT NOT NULL UNIQUE,      -- sha256(токена), як і для ключів
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    expires_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS request_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    key_id    INTEGER,                     -- NULL для публічних/неавтентифікованих
    method    TEXT NOT NULL,
    path      TEXT NOT NULL,
    status    INTEGER NOT NULL,
    ms        REAL NOT NULL,
    ip        TEXT
);
CREATE INDEX IF NOT EXISTS idx_log_key_ts ON request_log(key_id, ts);

CREATE TABLE IF NOT EXISTS rates (
    rate_date  TEXT NOT NULL,              -- YYYY-MM-DD
    code       TEXT NOT NULL,              -- USD, EUR...
    name       TEXT NOT NULL,
    rate       REAL NOT NULL,              -- гривень за 1 одиницю
    fetched_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    PRIMARY KEY (rate_date, code)
);

CREATE TABLE IF NOT EXISTS categories (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    owner   INTEGER NOT NULL,
    name    TEXT NOT NULL,
    color   TEXT NOT NULL DEFAULT '#888888',
    UNIQUE (owner, name)
);

CREATE TABLE IF NOT EXISTS expenses (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner        INTEGER NOT NULL,
    amount       REAL NOT NULL CHECK (amount > 0),
    currency     TEXT NOT NULL,
    category_id  INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    description  TEXT NOT NULL DEFAULT '',
    spent_on     TEXT NOT NULL,              -- YYYY-MM-DD
    amount_uah   REAL,                       -- за курсом НБУ на spent_on
    rate         REAL,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS conversions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    owner       INTEGER NOT NULL,
    amount      REAL NOT NULL,
    from_cur    TEXT NOT NULL,
    to_cur      TEXT NOT NULL,
    result      REAL NOT NULL,
    rate        REAL NOT NULL,
    rate_date   TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_expenses_owner_date ON expenses(owner, spent_on);
"""

_local = threading.local()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA journal_mode = WAL")
        _local.conn = c
    return c


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def row(r):
    return dict(r) if r is not None else None


def rows(rs):
    return [dict(r) for r in rs]


def close():
    """Закрити з'єднання поточного потоку (викликається в кінці запиту)."""
    c = getattr(_local, "conn", None)
    if c is not None:
        c.close()
        _local.conn = None
