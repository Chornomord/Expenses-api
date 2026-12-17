#!/usr/bin/env python3
"""Адміністрування ключів API.

  python3 manage.py create-key "Ім'я" [--limit 60]
  python3 manage.py list-keys
  python3 manage.py revoke-key ID
  python3 manage.py make-admin ЛОГІН [--off]   # доступ до адмін-панелі (--off — забрати)
"""
import argparse

from expenses_api import auth, crypto, db


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-key"); c.add_argument("name"); c.add_argument("--limit", type=int, default=60)
    sub.add_parser("list-keys")
    r = sub.add_parser("revoke-key"); r.add_argument("id", type=int)
    m = sub.add_parser("make-admin"); m.add_argument("username"); m.add_argument("--off", action="store_true")
    a = p.parse_args()
    db.init()
    if a.cmd == "create-key":
        key = auth.create_key(a.name, a.limit)
        print("Новий ключ (показується лише один раз):")
        print(key)
    elif a.cmd == "list-keys":
        for k in db.conn().execute("SELECT k.id, k.name, k.prefix, k.active, k.is_admin, k.rate_limit, k.created_at, "
                                   "c.username FROM api_keys k LEFT JOIN credentials c ON c.key_id = k.id"):
            login = crypto.decrypt(k["username"], "username") if k["username"] else "—"
            print(f"{k['id']:>3}  {k['prefix']}…  {'active ' if k['active'] else 'revoked'}  "
                  f"{'admin ' if k['is_admin'] else '      '}{k['rate_limit']}/min  {k['created_at']}  "
                  f"@{login}  {k['name']}")
    elif a.cmd == "revoke-key":
        with db.conn() as c:
            n = c.execute("UPDATE api_keys SET active=0 WHERE id=?", (a.id,)).rowcount
        print("Відкликано" if n else "Ключ не знайдено")
    elif a.cmd == "make-admin":
        row = db.conn().execute("SELECT key_id FROM credentials WHERE username_idx = ?",
                                (crypto.blind_index(a.username),)).fetchone()
        if row is None:
            print("Логін не знайдено"); return
        with db.conn() as c:
            c.execute("UPDATE api_keys SET is_admin = ? WHERE id = ?", (0 if a.off else 1, row["key_id"]))
        print(f"@{a.username}: " + ("більше не адміністратор" if a.off else "тепер адміністратор"))


if __name__ == "__main__":
    main()
