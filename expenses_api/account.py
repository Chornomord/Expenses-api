"""Інформація про поточний ключ і його журнал запитів."""
from . import crypto, db
from .categories import int_id
from .server import router


@router.add("GET", "/v1/me", summary="Поточний ключ: ім'я, ліміт, кількість запитів")
def me(req):
    k = req.key
    c = db.conn()
    total = c.execute("SELECT COUNT(*) FROM request_log WHERE key_id=?", (k["id"],)).fetchone()[0]
    last = c.execute("SELECT MAX(ts) FROM request_log WHERE key_id=?", (k["id"],)).fetchone()[0]
    cred = c.execute("SELECT username FROM credentials WHERE key_id=?", (k["id"],)).fetchone()
    return 200, {"id": k["id"], "name": k["name"], "key_prefix": k["prefix"] + "…",
                 "username": crypto.decrypt(cred["username"], "username") if cred else None,
                 "auth_via": "session" if "session_hash" in k else "api_key",
                 "rate_limit_per_min": k["rate_limit"], "requests_total": total, "last_request": last}


@router.add("GET", "/v1/logs", summary="Останні запити цього ключа ?limit=50")
def logs(req):
    limit = min(int_id(req.query.get("limit", "50")), 500)
    rs = db.conn().execute("SELECT ts, method, path, status, ms FROM request_log WHERE key_id=? "
                           "ORDER BY id DESC LIMIT ?", (req.key["id"], limit)).fetchall()
    return 200, db.rows(rs)
