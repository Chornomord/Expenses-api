"""Статистика витрат. Суми зводяться до гривні за курсом на дату кожної
витрати (amount_uah), а потім за бажанням — у будь-яку валюту за
сьогоднішнім курсом (?currency=USD)."""
import calendar
import re
from datetime import date, timedelta

from . import crypto, db, nbu
from .categories import int_id, owner
from .expenses import parse_date, prepare
from .server import ApiError, router


def month_bounds(m, start=1):
    """Межі «місяця» користувача.
    start=1:  '2026-12' -> ('2026-12-01', '2026-12-31')  — календарний місяць
    start=25: '2026-12' -> ('2026-11-25', '2026-12-24')  — напр. від зарплати до зарплати;
              такий період носить назву місяця, у якому закінчується."""
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", m):
        raise ApiError(400, "month: expected YYYY-MM")
    y, mo = map(int, m.split("-"))
    if start <= 1:
        return f"{m}-01", f"{m}-{calendar.monthrange(y, mo)[1]:02d}"
    return f"{prev_month(m)}-{start:02d}", f"{m}-{start - 1:02d}"


def month_start(req):
    return (req.key or {}).get("month_start", 1) or 1


def period_key(start):
    """SQL-вираз: до якого «місяця» користувача належить e.spent_on."""
    if start <= 1:
        return "substr(e.spent_on,1,7)"
    return (f"CASE WHEN CAST(strftime('%d', e.spent_on) AS INTEGER) >= {int(start)} "
            f"THEN strftime('%Y-%m', date(e.spent_on, 'start of month', '+1 month')) "
            f"ELSE substr(e.spent_on,1,7) END")


def current_month(start=1):
    """Назва поточного «місяця» користувача (з 25-го грудня при start=25 це вже січень)."""
    t = date.today()
    m = t.isoformat()[:7]
    if start > 1 and t.day >= start:
        y, mo = t.year + (t.month == 12), t.month % 12 + 1
        m = f"{y}-{mo:02d}"
    return m


def prev_month(m):
    y, mo = map(int, m.split("-"))
    return f"{y - 1}-12" if mo == 1 else f"{y}-{mo - 1:02d}"


def period(req, kind="expense", month=None):
    q, args = ["e.owner=?", "e.amount_uah IS NOT NULL", "e.kind=?"], [owner(req), kind]
    month = month or req.query.get("month")
    if month:
        frm, to = month_bounds(month, month_start(req))
        q += ["e.spent_on >= ?", "e.spent_on <= ?"]; args += [frm, to]
    if "from" in req.query:
        q.append("e.spent_on >= ?"); args.append(parse_date(req.query["from"], "from"))
    if "to" in req.query:
        q.append("e.spent_on <= ?"); args.append(parse_date(req.query["to"], "to"))
    return " AND ".join(q), args


def converter(req):
    cur = req.query.get("currency", "UAH").upper()
    if cur == "UAH":
        return cur, (lambda x: round(x, 2)), None
    r, info = nbu.rate(cur, date.today())
    return cur, (lambda x: round(x / r, 2)), {"rate": r, "date": info["date"], "stale": info["stale"]}


@router.add("GET", "/v1/stats/summary",
            summary="Підсумок по категоріях ?month=YYYY-MM або ?from=&to=, &currency=UAH")
def summary(req):
    prepare(owner(req))
    where, args = period(req)
    cur, conv, rate_info = converter(req)
    c = db.conn()
    tot = c.execute(f"SELECT COUNT(*), COALESCE(SUM(amount_uah),0) FROM expenses e WHERE {where}", args).fetchone()
    rs = c.execute(f"SELECT e.category_id, COALESCE(c.name, 'Без категорії') AS category, "
                   f"COALESCE(c.color, '#888888') AS color, COUNT(*) AS count, SUM(e.amount_uah) AS uah "
                   f"FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                   f"WHERE {where} GROUP BY e.category_id ORDER BY uah DESC", args).fetchall()
    pending = c.execute("SELECT COUNT(*) FROM expenses WHERE owner=? AND amount_uah IS NULL",
                        (owner(req),)).fetchone()[0]
    total = tot[1]
    iw, ia = period(req, "income")
    income = c.execute(f"SELECT COALESCE(SUM(amount_uah),0) FROM expenses e WHERE {iw}", ia).fetchone()[0]
    # порівняння з попереднім місяцем
    prev, prev_by = None, {}
    month = req.query.get("month")
    if month:
        pw, pa = period(req, month=prev_month(month))
        prev = c.execute(f"SELECT COALESCE(SUM(amount_uah),0) FROM expenses e WHERE {pw}", pa).fetchone()[0]
        prev_by = {r[0]: r[1] for r in c.execute(
            f"SELECT e.category_id, SUM(e.amount_uah) FROM expenses e WHERE {pw} GROUP BY e.category_id", pa)}

    def change(now, before):
        return round((now - before) / before * 100) if before else None

    return 200, {
        "currency": cur, "count": tot[0], "total": conv(total),
        "income": conv(income), "balance": conv(income - total),
        "month": month, "prev_month": prev_month(month) if month else None,
        "period": dict(zip(("from", "to"), month_bounds(month, month_start(req)))) if month else None,
        "prev_total": conv(prev) if prev is not None else None,
        "change_pct": change(total, prev) if prev is not None else None,
        "by_category": [{"category_id": r["category_id"], "category": crypto.decrypt(r["category"], "category"), "color": r["color"],
                         "count": r["count"], "total": conv(r["uah"]),
                         "share": round(r["uah"] / total * 100, 1) if total else 0,
                         "prev_total": conv(prev_by.get(r["category_id"], 0)) if month else None,
                         "change_pct": change(r["uah"], prev_by.get(r["category_id"], 0)) if month else None}
                        for r in rs],
        "conversion": rate_info, "not_converted": pending,
    }


@router.add("GET", "/v1/stats/daily", summary="Витрати по днях місяця ?month=YYYY-MM&currency=UAH")
def daily(req):
    prepare(owner(req))
    month = req.query.get("month") or current_month(month_start(req))
    where, args = period(req, month=month)
    cur, conv, rate_info = converter(req)
    sums = dict(db.conn().execute(f"SELECT e.spent_on, SUM(e.amount_uah) FROM expenses e WHERE {where} "
                                  f"GROUP BY e.spent_on", args).fetchall())
    frm, to = map(date.fromisoformat, month_bounds(month, month_start(req)))
    days = [(frm + timedelta(days=i)).isoformat() for i in range((to - frm).days + 1)]
    return 200, {"currency": cur, "month": month, "from": frm.isoformat(), "to": to.isoformat(), "conversion": rate_info,
                 "days": [{"date": d, "total": conv(sums.get(d, 0))} for d in days]}


@router.add("GET", "/v1/budgets", summary="Бюджети категорій на місяць: ліміт і витрачено (грн) ?month=YYYY-MM")
def budgets(req):
    prepare(owner(req))
    month = req.query.get("month") or current_month(month_start(req))
    where, args = period(req, month=month)
    c = db.conn()
    spent = dict(c.execute(f"SELECT e.category_id, SUM(e.amount_uah) FROM expenses e WHERE {where} "
                           f"GROUP BY e.category_id", args).fetchall())
    rs = c.execute("SELECT id, name, color, budget FROM categories WHERE owner=? AND budget IS NOT NULL",
                   (owner(req),)).fetchall()
    out = [{"category_id": r["id"], "category": crypto.decrypt(r["name"], "category"), "color": r["color"],
            "budget": r["budget"], "spent": round(spent.get(r["id"], 0), 2),
            "percent": round(spent.get(r["id"], 0) / r["budget"] * 100)} for r in rs]
    return 200, {"month": month, "items": sorted(out, key=lambda x: -x["percent"])}


@router.add("GET", "/v1/stats/monthly", summary="Витрати по місяцях ?from=&to=&currency=UAH")
def monthly(req):
    prepare(owner(req))
    where, args = period(req)
    cur, conv, rate_info = converter(req)
    pk = period_key(month_start(req))
    rs = db.conn().execute(f"SELECT {pk} AS month, COUNT(*) AS count, SUM(e.amount_uah) AS uah "
                           f"FROM expenses e WHERE {where} GROUP BY month ORDER BY month", args).fetchall()
    iw, ia = period(req, "income")
    inc = dict(db.conn().execute(f"SELECT {pk}, SUM(e.amount_uah) FROM expenses e "
                                 f"WHERE {iw} GROUP BY 1", ia).fetchall())
    return 200, {"currency": cur, "conversion": rate_info,
                 "months": [{"month": r["month"], "count": r["count"], "total": conv(r["uah"]),
                             "income": conv(inc.get(r["month"], 0))} for r in rs]}


@router.add("GET", "/v1/stats/top", summary="Найбільші витрати ?limit=5&from=&to=")
def top(req):
    prepare(owner(req))
    where, args = period(req)
    limit = min(int_id(req.query.get("limit", "5")), 50)
    rs = db.conn().execute(
        f"SELECT e.id, e.spent_on, e.description, e.amount, e.currency, e.amount_uah "
        f"FROM expenses e WHERE {where} ORDER BY e.amount_uah DESC LIMIT ?",
        (*args, limit)).fetchall()
    return 200, [{**db.row(r), "description": crypto.decrypt(r["description"], "description")} for r in rs]