"""Статистика витрат. Суми зводяться до гривні за курсом на дату кожної
витрати (amount_uah), а потім за бажанням — у будь-яку валюту за
сьогоднішнім курсом (?currency=USD)."""
from datetime import date

from . import db, nbu
from .categories import int_id, owner
from .expenses import fill_missing_uah, parse_date
from .server import router


def period(req):
    q, args = ["e.owner=?", "e.amount_uah IS NOT NULL"], [owner(req)]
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
            summary="Підсумок за період по категоріях ?from=&to=&currency=UAH")
def summary(req):
    fill_missing_uah(owner(req))
    where, args = period(req)
    cur, conv, rate_info = converter(req)
    c = db.conn()
    tot = c.execute(f"SELECT COUNT(*), COALESCE(SUM(amount_uah),0) FROM expenses e WHERE {where}", args).fetchone()
    rs = c.execute(f"SELECT COALESCE(c.name, 'Без категорії') AS category, COUNT(*) AS count, "
                   f"SUM(e.amount_uah) AS uah FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                   f"WHERE {where} GROUP BY category ORDER BY uah DESC", args).fetchall()
    pending = c.execute("SELECT COUNT(*) FROM expenses WHERE owner=? AND amount_uah IS NULL",
                        (owner(req),)).fetchone()[0]
    total = tot[1]
    return 200, {
        "currency": cur, "count": tot[0], "total": conv(total),
        "by_category": [{"category": r["category"], "count": r["count"], "total": conv(r["uah"]),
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
    return 200, db.rows(rs)