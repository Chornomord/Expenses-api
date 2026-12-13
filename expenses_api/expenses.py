"""CRUD операцій: витрати (kind=expense) і доходи (kind=income)."""
import re
from datetime import date, datetime, timedelta, timezone

from . import crypto, db, nbu
from .categories import int_id, owner
from .server import ApiError, router

CURRENCY = re.compile(r"^[A-Z]{3}$")
KINDS = ("expense", "income")
FIELDS = "e.id, e.kind, e.amount, e.currency, e.category_id, c.name AS category, c.color, e.description, " \
         "e.spent_on, e.amount_uah, e.rate, e.recurring_id, e.created_at"


def latest_date():
    """Найпізніша дата, яка вже настала хоч десь на Землі (UTC+14).

    Користувач вказує дату за своїм місцевим часом: у Києві вже 14-те, а на
    сервері (UTC) ще 13-те — така дата не «майбутня»."""
    return (datetime.now(timezone.utc) + timedelta(hours=14)).date()


def parse_date(s, field):
    try:
        return date.fromisoformat(str(s)).isoformat()
    except ValueError:
        raise ApiError(400, f"{field}: expected YYYY-MM-DD")


def validate(body, uid, partial=False, allow_future=False):
    out = {}
    if "kind" in body or not partial:
        kind = str(body.get("kind", "expense"))
        if kind not in KINDS:
            raise ApiError(400, "kind: expense or income")
        out["kind"] = kind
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
        text = str(body["description"])[:200]
        out["description"] = crypto.encrypt(text, "description") if text else ""
    if "spent_on" in body or not partial:
        out["spent_on"] = parse_date(body.get("spent_on", date.today().isoformat()), "spent_on")
        if out["spent_on"] > latest_date().isoformat() and not allow_future:
            raise ApiError(400, "spent_on: date in the future")
    return out


def with_uah(data, uid, eid=None):
    """Рахує amount_uah за курсом НБУ на дату витрати.

    Якщо НБУ недоступний і в кеші немає курсу, витрату все одно
    зберігаємо (amount_uah = NULL) — її перерахує /v1/stats пізніше.
    """
    if eid is not None:
        cur = db.conn().execute("SELECT amount, currency, spent_on FROM expenses WHERE id=?", (eid,)).fetchone()
        merged = {**dict(cur), **data}
    else:
        merged = data
    if merged["currency"] == "UAH":
        data["rate"], data["amount_uah"] = 1.0, merged["amount"]
        return data
    try:
        # курс НБУ — на дату операції, але не пізніше «сьогодні» сервера (завтрашнього курсу ще може не бути)
        d = min(date.fromisoformat(merged["spent_on"]), date.today())
        r, info = nbu.rate(merged["currency"], d)
        data["rate"], data["amount_uah"] = r, round(merged["amount"] * r, 2)
    except ApiError as e:
        if e.status == 400:      # невідома валюта — помилка клієнта
            raise
        data["rate"] = data["amount_uah"] = None
    return data


def fill_missing_uah(uid):
    """Дорахувати amount_uah там, де під час створення НБУ був недоступний."""
    rs = db.conn().execute("SELECT id FROM expenses WHERE owner=? AND amount_uah IS NULL", (uid,)).fetchall()
    for r in rs:
        data = with_uah({}, uid, r["id"])
        if data.get("amount_uah") is not None:
            with db.conn() as c:
                c.execute("UPDATE expenses SET rate=?, amount_uah=? WHERE id=?",
                          (data["rate"], data["amount_uah"], r["id"]))


def prepare(uid):
    """Перед читанням: дописати регулярні платежі, що настали, і дорахувати гривні."""
    from . import recurring
    recurring.apply(uid)
    fill_missing_uah(uid)


def plain(r):
    """Розшифрувати опис і назву категорії в рядку результату."""
    d = db.row(r)
    if "description" in d:
        d["description"] = crypto.decrypt(d["description"], "description")
    if "category" in d:
        d["category"] = crypto.decrypt(d["category"], "category")
    return d


def fetch(eid, uid):
    r = db.conn().execute(f"SELECT {FIELDS} FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                          "WHERE e.id=? AND e.owner=?", (eid, uid)).fetchone()
    if r is None:
        raise ApiError(404, "expense not found")
    return plain(r)


@router.add("GET", "/v1/expenses",
            summary="Список операцій; фільтри ?kind=&q=&from=&to=&category_id=&currency=&limit=&offset=")
def list_expenses(req):
    prepare(owner(req))
    q, args = ["e.owner=?"], [owner(req)]
    if "kind" in req.query:
        if req.query["kind"] not in KINDS:
            raise ApiError(400, "kind: expense or income")
        q.append("e.kind = ?"); args.append(req.query["kind"])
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
    sql = (f"SELECT {FIELDS} FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
           f"WHERE {where} ORDER BY e.spent_on DESC, e.id DESC")
    text = req.query.get("q", "").strip().casefold()
    if text:
        # опис і назва категорії зашифровані — шукаємо вже після розшифрування
        items = [d for d in map(plain, c.execute(sql, args).fetchall())
                 if text in d["description"].casefold() or text in (d["category"] or "").casefold()]
        return 200, {"total": len(items), "limit": limit, "offset": offset, "items": items[offset:offset + limit]}
    total = c.execute(f"SELECT COUNT(*) FROM expenses e WHERE {where}", args).fetchone()[0]
    rs = c.execute(sql + " LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
    return 200, {"total": total, "limit": limit, "offset": offset, "items": [plain(r) for r in rs]}


@router.add("GET", "/v1/expenses/{id}", summary="Одна витрата")
def get_expense(req):
    return 200, fetch(int_id(req.params["id"]), owner(req))


@router.add("POST", "/v1/expenses",
            summary="Додати операцію {amount, kind?, currency?, category_id?, description?, spent_on?}")
def create_expense(req):
    data = with_uah(validate(req.json(), owner(req)), owner(req))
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
    if {"amount", "currency", "spent_on"} & data.keys():
        data = with_uah(data, owner(req), eid)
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
