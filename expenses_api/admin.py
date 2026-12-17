"""Адмін-панель: хто користується сервісом і чи активний.

Доступ лише для акаунтів з is_admin=1 (призначається на сервері:
python3 manage.py make-admin <логін>). Іншим — 403.

Адміністратор бачить тільки службові відомості: логін, ім'я, коли
створено, коли востаннє був запит, скільки активних сесій і скільки
операцій. Вміст операцій (суми, описи, категорії) сюди не потрапляє.

Статус рахується з журналу запитів (request_log):
  online    — запит за останні 5 хвилин;
  active    — за останні 7 днів;
  inactive  — давніше або жодного разу;
  blocked   — акаунт вимкнено (active=0).
"""
from datetime import datetime, timedelta, timezone

from . import crypto, db
from .server import ApiError, router

ONLINE_MIN, ACTIVE_DAYS = 5, 7


def require_admin(req):
    if not req.key.get("is_admin"):
        raise ApiError(403, "admin only")


def _ago(**kw):
    """Мітка часу в тому ж форматі, що й request_log.ts (для порівняння рядків)."""
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat(timespec="milliseconds")


def _sess_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def status_of(active, last_seen):
    if not active:
        return "blocked"
    if last_seen and last_seen >= _ago(minutes=ONLINE_MIN):
        return "online"
    if last_seen and last_seen >= _ago(days=ACTIVE_DAYS):
        return "active"
    return "inactive"


@router.add("GET", "/v1/admin/users",
            summary="Адмін: усі користувачі — логін, ім'я, статус, остання активність, сесії, кількість операцій")
def users(req):
    require_admin(req)
    week, now = _ago(days=7), _sess_now()
    rs = db.conn().execute("""
        SELECT k.id, k.name, k.active, k.is_admin, k.created_at, k.rate_limit, c.username,
               (SELECT MAX(ts) FROM request_log r WHERE r.key_id = k.id) AS last_seen,
               (SELECT COUNT(*) FROM request_log r WHERE r.key_id = k.id AND r.ts >= ?) AS requests_7d,
               (SELECT COUNT(*) FROM sessions s WHERE s.key_id = k.id AND s.expires_at > ?) AS sessions,
               (SELECT MAX(created_at) FROM sessions s WHERE s.key_id = k.id) AS last_login,
               (SELECT COUNT(*) FROM expenses e WHERE e.owner = k.id) AS operations
        FROM api_keys k LEFT JOIN credentials c ON c.key_id = k.id""", (week, now)).fetchall()
    out = []
    for r in rs:
        d = db.row(r)
        d["username"] = crypto.decrypt(d["username"], "username") if d["username"] else None
        d["active"], d["is_admin"] = bool(d["active"]), bool(d["is_admin"])
        d["status"] = status_of(d["active"], d["last_seen"])
        out.append(d)
    # спершу онлайн, далі активні, неактивні, заблоковані; усередині — хто був пізніше, той вище
    order = {"online": 0, "active": 1, "inactive": 2, "blocked": 3}
    out.sort(key=lambda u: u["last_seen"] or "", reverse=True)
    out.sort(key=lambda u: order[u["status"]])
    return 200, {"items": out, "total": len(out), "online_minutes": ONLINE_MIN, "active_days": ACTIVE_DAYS}


@router.add("GET", "/v1/admin/stats",
            summary="Адмін: підсумки — користувачі, онлайн, активні за день і тиждень, нові, операції, активність по днях")
def stats(req):
    require_admin(req)
    c = db.conn()
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
    # заблоковані акаунти не рахуються ні онлайн, ні активними — як і в списку користувачів
    distinct_since = lambda ts: one("SELECT COUNT(DISTINCT r.key_id) FROM request_log r JOIN api_keys k ON k.id = r.key_id "
                                    "WHERE k.active = 1 AND r.ts >= ?", ts)
    week_ago_created = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    days = [(datetime.now(timezone.utc) - timedelta(days=i)).date().isoformat() for i in range(13, -1, -1)]
    per_day = dict(c.execute(
        "SELECT substr(r.ts, 1, 10) AS d, COUNT(DISTINCT r.key_id) FROM request_log r JOIN api_keys k ON k.id = r.key_id "
        "WHERE k.active = 1 AND r.ts >= ? GROUP BY d", (days[0],)).fetchall())
    return 200, {
        "users": one("SELECT COUNT(*) FROM api_keys"),
        "blocked": one("SELECT COUNT(*) FROM api_keys WHERE active = 0"),
        "online": distinct_since(_ago(minutes=ONLINE_MIN)),
        "active_24h": distinct_since(_ago(hours=24)),
        "active_7d": distinct_since(_ago(days=7)),
        "new_7d": one("SELECT COUNT(*) FROM api_keys WHERE created_at >= ?", week_ago_created),
        "operations": one("SELECT COUNT(*) FROM expenses"),
        "requests_24h": one("SELECT COUNT(*) FROM request_log WHERE ts >= ?", _ago(hours=24)),
        "daily_active": [{"date": d, "users": per_day.get(d, 0)} for d in days],
    }
