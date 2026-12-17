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
    username    TEXT NOT NULL,             -- зашифровано (crypto.py)
    username_idx TEXT,                     -- сліпий індекс для пошуку при вході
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
    name    TEXT NOT NULL,                  -- зашифровано
    name_idx TEXT,                          -- сліпий індекс (owner, назва) для унікальності
    color   TEXT NOT NULL DEFAULT '#888888',
    budget  REAL                            -- місячний ліміт у гривнях (NULL = без ліміту)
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
    kind         TEXT NOT NULL DEFAULT 'expense',  -- expense | income
    recurring_id INTEGER,                    -- створено регулярним платежем
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS recurring (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    owner        INTEGER NOT NULL,
    kind         TEXT NOT NULL DEFAULT 'expense',
    amount       REAL NOT NULL CHECK (amount > 0),
    currency     TEXT NOT NULL,
    category_id  INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    description  TEXT NOT NULL DEFAULT '',   -- зашифровано
    day          INTEGER NOT NULL,           -- число місяця 1..31 (у коротких місяцях — останній день)
    next_on      TEXT NOT NULL,              -- дата наступного запису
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


def _columns(c, table):
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}


def migrate(c):
    """Оновлення бази попередніх версій: нові колонки і шифрування
    відкритих даних. Безпечно запускати повторно."""
    from . import crypto
    changed = 0
    if "username_idx" not in _columns(c, "credentials"):
        c.execute("ALTER TABLE credentials ADD COLUMN username_idx TEXT")
    if "name_idx" not in _columns(c, "categories"):
        c.execute("ALTER TABLE categories ADD COLUMN name_idx TEXT")
    if "is_admin" not in _columns(c, "api_keys"):
        # адміністратор бачить адмін-панель (список користувачів); призначається через manage.py
        c.execute("ALTER TABLE api_keys ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
    if "month_start" not in _columns(c, "api_keys"):
        # з якого числа починається «місяць» користувача (напр. день зарплати); 1 = календарний місяць
        c.execute("ALTER TABLE api_keys ADD COLUMN month_start INTEGER NOT NULL DEFAULT 1")
    if "budget" not in _columns(c, "categories"):
        c.execute("ALTER TABLE categories ADD COLUMN budget REAL")
    if "kind" not in _columns(c, "expenses"):
        c.execute("ALTER TABLE expenses ADD COLUMN kind TEXT NOT NULL DEFAULT 'expense'")
    if "recurring_id" not in _columns(c, "expenses"):
        c.execute("ALTER TABLE expenses ADD COLUMN recurring_id INTEGER")
    for r in c.execute("SELECT key_id, username FROM credentials WHERE username NOT LIKE 'enc:%'").fetchall():
        changed += 1
        c.execute("UPDATE credentials SET username=?, username_idx=? WHERE key_id=?",
                  (crypto.encrypt(r["username"], "username"), crypto.blind_index(r["username"]), r["key_id"]))
    for r in c.execute("SELECT id, owner, name FROM categories WHERE name NOT LIKE 'enc:%'").fetchall():
        changed += 1
        c.execute("UPDATE categories SET name=?, name_idx=? WHERE id=?",
                  (crypto.encrypt(r["name"], "category"), crypto.blind_index(r["owner"], r["name"]), r["id"]))
    for r in c.execute("SELECT id, description FROM expenses WHERE description NOT LIKE 'enc:%' "
                       "AND description <> ''").fetchall():
        changed += 1
        c.execute("UPDATE expenses SET description=? WHERE id=?",
                  (crypto.encrypt(r["description"], "description"), r["id"]))
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_credentials_username ON credentials(username_idx)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_categories_name ON categories(owner, name_idx)")
    return changed


def init():
    with conn() as c:
        c.executescript(SCHEMA)
        changed = migrate(c)
    if changed:
        # переписати файл бази, щоб у вільних сторінках не лишилось відкритого тексту
        conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn().execute("VACUUM")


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
