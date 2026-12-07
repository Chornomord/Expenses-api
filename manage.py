#!/usr/bin/env python3
"""Адміністрування ключів API.

  python3 manage.py create-key "Ім'я" [--limit 60]
  python3 manage.py list-keys
  python3 manage.py revoke-key ID
"""
import argparse

from expenses_api import auth, db


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-key"); c.add_argument("name"); c.add_argument("--limit", type=int, default=60)
    sub.add_parser("list-keys")
    r = sub.add_parser("revoke-key"); r.add_argument("id", type=int)
    a = p.parse_args()
    db.init()
    if a.cmd == "create-key":
        key = auth.create_key(a.name, a.limit)
        print("Новий ключ (показується лише один раз):")
        print(key)
    elif a.cmd == "list-keys":
        for k in db.conn().execute("SELECT id, name, prefix, active, rate_limit, created_at FROM api_keys"):
            print(f"{k['id']:>3}  {k['prefix']}…  {'active ' if k['active'] else 'revoked'}  "
                  f"{k['rate_limit']}/min  {k['created_at']}  {k['name']}")
    elif a.cmd == "revoke-key":
        with db.conn() as c:
            n = c.execute("UPDATE api_keys SET active=0 WHERE id=?", (a.id,)).rowcount
        print("Відкликано" if n else "Ключ не знайдено")


if __name__ == "__main__":
    main()
