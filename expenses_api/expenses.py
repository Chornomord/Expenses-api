"""CRUD витрат."""
import re
from datetime import date

from . import db
from .categories import int_id, owner
from .server import ApiError, router

CURRENCY = re.compile(r"^[A-Z]{3}$")
FIELDS = "e.id, e.amount, e.currency, e.category_id, c.name AS category, e.description, " \
         "e.spent_on, e.amount_uah, e.rate, e.created_at"


def parse_date(s, field):
    try:
        return date.fromisoformat(str(s)).isoformat()
    except ValueError:
        raise ApiError(400, f"{field}: expected YYYY-MM-DD")


def validate(body, uid, partial=False):
    out = {}
    if "amount" in body or not partial:
        try:
            amount = round(float(body.get("amount")), 2)
        except (TypeError, ValueError):
            raise ApiError(400, "amount: number required")
        if not 0 < amount < 1e9:
            raise ApiError(400, "amount: must be > 0")
        out["amount"] = amount
    if "currency" in body or not partial:
        cur = str(body.get("currency", "UAH")).upper()
        if not CURRENCY.match(cur):
            raise ApiError(400, "currency: ISO 4217 code like USD")
        out["currency"] = cur
    if "category_id" in body:
        cid = body["category_id"]
        if cid is not None:
            if not isinstance(cid, int) or db.conn().execute(
                    "SELECT 1 FROM categories WHERE id=? AND owner=?", (cid, uid)).fetchone() is None:
                raise ApiError(400, "category_id: unknown category")
        out["category_id"] = cid
    if "description" in body:
        out["description"] = str(body["description"])[:200]
    if "spent_on" in body or not partial:
        out["spent_on"] = parse_date(body.get("spent_on", date.today().isoformat()), "spent_on")
        if out["spent_on"] > date.today().isoformat():
            raise ApiError(400, "spent_on: date in the future")
    return out


def fetch(eid, uid):
    r = db.conn().execute(f"SELECT {FIELDS} FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                          "WHERE e.id=? AND e.owner=?", (eid, uid)).fetchone()
    if r is None:
        raise ApiError(404, "expense not found")
    return db.row(r)


@router.add("GET", "/v1/expenses",
            summary="Список витрат; фільтри ?from=&to=&category_id=&currency=&limit=&offset=")
def list_expenses(req):
    q, args = ["e.owner=?"], [owner(req)]
    if "from" in req.query:
        q.append("e.spent_on >= ?"); args.append(parse_date(req.query["from"], "from"))
    if "to" in req.query:
        q.append("e.spent_on <= ?"); args.append(parse_date(req.query["to"], "to"))
    if "category_id" in req.query:
        q.append("e.category_id = ?"); args.append(int_id(req.query["category_id"]))
    if "currency" in req.query:
        q.append("e.currency = ?"); args.append(req.query["currency"].upper())
    limit = min(int_id(req.query.get("limit", "100")), 500)
    offset = int_id(req.query.get("offset", "0"))
    where = " AND ".join(q)
    c = db.conn()
    total = c.execute(f"SELECT COUNT(*) FROM expenses e WHERE {where}", args).fetchone()[0]
    rs = c.execute(f"SELECT {FIELDS} FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                   f"WHERE {where} ORDER BY e.spent_on DESC, e.id DESC LIMIT ? OFFSET ?",
                   (*args, limit, offset)).fetchall()
    return 200, {"total": total, "limit": limit, "offset": offset, "items": db.rows(rs)}


@router.add("GET", "/v1/expenses/{id}", summary="Одна витрата")
def get_expense(req):
    return 200, fetch(int_id(req.params["id"]), owner(req))


@router.add("POST", "/v1/expenses",
            summary="Додати витрату {amount, currency?, category_id?, description?, spent_on?}")
def create_expense(req):
    data = validate(req.json(), owner(req))
    cols = ", ".join(["owner", *data])
    marks = ", ".join("?" * (len(data) + 1))
    with db.conn() as c:
        cur = c.execute(f"INSERT INTO expenses ({cols}) VALUES ({marks})", (owner(req), *data.values()))
    return 201, fetch(cur.lastrowid, owner(req))


@router.add("PUT", "/v1/expenses/{id}", summary="Змінити витрату (будь-які поля)")
def update_expense(req):
    eid = int_id(req.params["id"])
    fetch(eid, owner(req))
    data = validate(req.json(), owner(req), partial=True)
    if data:
        sets = ", ".join(f"{k}=?" for k in data)
        with db.conn() as c:
            c.execute(f"UPDATE expenses SET {sets} WHERE id=? AND owner=?", (*data.values(), eid, owner(req)))
    return 200, fetch(eid, owner(req))


@router.add("DELETE", "/v1/expenses/{id}", summary="Видалити витрату")
def delete_expense(req):
    eid = int_id(req.params["id"])
    fetch(eid, owner(req))
    with db.conn() as c:
        c.execute("DELETE FROM expenses WHERE id=? AND owner=?", (eid, owner(req)))
    return 204, None
