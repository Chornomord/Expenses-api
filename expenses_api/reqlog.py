"""Логування запитів: хто (ключ), коли, метод, шлях, статус, тривалість.

Пишемо в два місця: таблиця request_log (для /v1/logs і /v1/me) і
текстовий файл LOG_PATH (рядок на запит, зручно дивитися tail -f).
"""
import threading
from datetime import datetime, timezone

from . import config, db

_file_lock = threading.Lock()


def write(key, method, path, status, ms, ip):
    ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    key_id = key["id"] if key else None
    try:
        with db.conn() as c:
            c.execute("INSERT INTO request_log (ts, key_id, method, path, status, ms, ip) VALUES (?,?,?,?,?,?,?)",
                      (ts, key_id, method, path, status, round(ms, 1), ip))
        who = f"{key['prefix']}…({key['name']})" if key else "-"
        with _file_lock, open(config.LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{ts} {ip} {who} {method} {path} {status} {ms:.1f}ms\n")
    except Exception:
        pass  # логування не повинно ламати відповідь
