"""Статистика витрат. Суми зводяться до гривні за курсом на дату кожної
витрати (amount_uah), а потім за бажанням — у будь-яку валюту за
сьогоднішнім курсом (?currency=USD)."""
import calendar
import re
from datetime import date

from . import crypto, db, nbu
from .categories import int_id, owner
from .expenses import fill_missing_uah, parse_date
from .server import ApiError, router


def month_bounds(m):
    """'2026-12' -> ('2026-12-01', '2026-12-31')"""
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", m):
        raise ApiError(400, "month: expected YYYY-MM")
    y, mo = map(int, m.split("-"))
    return f"{m}-01", f"{m}-{calendar.monthrange(y, mo)[1]:02d}"


def period(req):
    q, args = ["e.owner=?", "e.amount_uah IS NOT NULL"], [owner(req)]
    if "month" in req.query:
        frm, to = month_bounds(req.query["month"])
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
    fill_missing_uah(owner(req))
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
    return 200, {
        "currency": cur, "count": tot[0], "total": conv(total),
        "month": req.query.get("month"),
        "by_category": [{"category_id": r["category_id"], "category": crypto.decrypt(r["category"], "category"), "color": r["color"],
                         "count": r["count"], "total": conv(r["uah"]),
                         "share": round(r["uah"] / total * 100, 1) if total else 0} for r in rs],
        "conversion": rate_info, "not_converted": pending,
    }


@router.add("GET", "/v1/stats/monthly", summary="Витрати по місяцях ?from=&to=&currency=UAH")
def monthly(req):
    fill_missing_uah(owner(req))
    where, args = period(req)
    cur, conv, rate_info = converter(req)
    rs = db.conn().execute(f"SELECT substr(e.spent_on,1,7) AS month, COUNT(*) AS count, SUM(e.amount_uah) AS uah "
                           f"FROM expenses e WHERE {where} GROUP BY month ORDER BY month", args).fetchall()
    return 200, {"currency": cur, "conversion": rate_info,
                 "months": [{"month": r["month"], "count": r["count"], "total": conv(r["uah"])} for r in rs]}


@router.add("GET", "/v1/stats/top", summary="Найбільші витрати ?limit=5&from=&to=")
def top(req):
    fill_missing_uah(owner(req))
    where, args = period(req)
    limit = min(int_id(req.query.get("limit", "5")), 50)
    rs = db.conn().execute(
        f"SELECT e.id, e.spent_on, e.description, e.amount, e.currency, e.amount_uah "
        f"FROM expenses e WHERE {where} ORDER BY e.amount_uah DESC LIMIT ?",
        (*args, limit)).fetchall()
    return 200, [{**db.row(r), "description": crypto.decrypt(r["description"], "description")} for r in rs]