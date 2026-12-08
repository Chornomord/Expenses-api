"""Збережені конвертації валют: історія з можливістю видалення."""
from datetime import date

from . import db, nbu
from .categories import int_id, owner
from .expenses import CURRENCY, parse_date
from .server import ApiError, router

FIELDS = "id, amount, from_cur AS 'from', to_cur AS 'to', result, rate, rate_date, created_at"


@router.add("GET", "/v1/conversions", summary="Збережені конвертації ?limit=50")
def list_conversions(req):
    limit = min(int_id(req.query.get("limit", "50")), 500)
    rs = db.conn().execute(f"SELECT {FIELDS} FROM conversions WHERE owner=? ORDER BY id DESC LIMIT ?",
                           (owner(req), limit)).fetchall()
    return 200, db.rows(rs)


@router.add("POST", "/v1/conversions", summary="Конвертувати за курсом НБУ і зберегти {amount, from, to, date?}")
def create_conversion(req):
    body = req.json()
    try:
        amount = round(float(body.get("amount")), 2)
    except (TypeError, ValueError):
        raise ApiError(400, "amount: number required")
    if not 0 < amount < 1e12:
        raise ApiError(400, "amount: must be > 0")
    frm, to = str(body.get("from", "")).upper(), str(body.get("to", "")).upper()
    if not (CURRENCY.match(frm) and CURRENCY.match(to)):
        raise ApiError(400, "from/to: ISO 4217 codes like USD")
    d = date.fromisoformat(parse_date(body["date"], "date")) if body.get("date") else date.today()
    res = nbu.convert(amount, frm, to, d)
    with db.conn() as c:
        cur = c.execute("INSERT INTO conversions (owner, amount, from_cur, to_cur, result, rate, rate_date) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (owner(req), amount, frm, to, res["result"], res["rate"], res["date"]))
    row = db.conn().execute(f"SELECT {FIELDS} FROM conversions WHERE id=?", (cur.lastrowid,)).fetchone()
    return 201, {**db.row(row), "stale": res["stale"]}


@router.add("DELETE", "/v1/conversions/{id}", summary="Видалити збережену конвертацію")
def delete_conversion(req):
    cid = int_id(req.params["id"])
    with db.conn() as c:
        n = c.execute("DELETE FROM conversions WHERE id=? AND owner=?", (cid, owner(req))).rowcount
    if not n:
        raise ApiError(404, "conversion not found")
    return 204, None
