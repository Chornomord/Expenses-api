"""Регулярні платежі: підписки, оренда, зарплата тощо.

Правило задає суму і число місяця. Коли настає дата next_on, правило
само додає операцію (витрату або дохід) і переносить next_on на наступний
місяць. Перевірка відбувається під час читання даних (prepare у expenses.py),
тож окремий планувальник (cron) не потрібен: пропущені місяці
доописуються всі одразу.
"""
import calendar
from datetime import date

from . import crypto, db
from .categories import int_id, owner
from .expenses import validate, with_uah
from .server import ApiError, router

FIELDS = "r.id, r.kind, r.amount, r.currency, r.category_id, c.name AS category, c.color, " \
         "r.description, r.day, r.next_on"


def on_day(y, m, day):
    """Дата з числом day у місяці (у коротких місяцях — останній день)."""
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def next_month(d, day):
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return on_day(y, m, day)


def first_date(day, today=None):
    """Перший запис: цього місяця, якщо день ще не минув (або сьогодні), інакше наступного."""
    today = today or date.today()
    d = on_day(today.year, today.month, day)
    return d if d >= today else next_month(d, day)


def apply(uid):
    today = date.today().isoformat()
    c = db.conn()
    due = c.execute("SELECT * FROM recurring WHERE owner=? AND next_on<=?", (uid, today)).fetchall()
    for r in due:
        d = date.fromisoformat(r["next_on"])
        while d.isoformat() <= today:
            data = with_uah({"kind": r["kind"], "amount": r["amount"], "currency": r["currency"],
                             "category_id": r["category_id"], "description": r["description"],
                             "spent_on": d.isoformat(), "recurring_id": r["id"]}, uid)
            cols = ", ".join(["owner", *data])
            with c:
                c.execute(f"INSERT INTO expenses ({cols}) VALUES ({', '.join('?' * (len(data) + 1))})",
                          (uid, *data.values()))
            d = next_month(d, r["day"])
        with c:
            c.execute("UPDATE recurring SET next_on=? WHERE id=?", (d.isoformat(), r["id"]))


def plain(r):
    d = db.row(r)
    d["description"] = crypto.decrypt(d["description"], "description")
    d["category"] = crypto.decrypt(d["category"], "category")
    return d


def fetch(rid, uid):
    r = db.conn().execute(f"SELECT {FIELDS} FROM recurring r LEFT JOIN categories c ON c.id=r.category_id "
                          "WHERE r.id=? AND r.owner=?", (rid, uid)).fetchone()
    if r is None:
        raise ApiError(404, "recurring payment not found")
    return plain(r)


@router.add("GET", "/v1/recurring", summary="Регулярні платежі")
def list_recurring(req):
    rs = db.conn().execute(f"SELECT {FIELDS} FROM recurring r LEFT JOIN categories c ON c.id=r.category_id "
                           "WHERE r.owner=? ORDER BY r.day, r.id", (owner(req),)).fetchall()
    return 200, [plain(r) for r in rs]


@router.add("POST", "/v1/recurring",
            summary="Додати регулярний платіж {amount, day 1..31, kind?, currency?, category_id?, description?}")
def create_recurring(req):
    body = req.json()
    day = body.get("day")
    if not isinstance(day, int) or not 1 <= day <= 31:
        raise ApiError(400, "day: integer 1..31")
    data = validate({**body, "spent_on": date.today().isoformat()}, owner(req))
    data.pop("spent_on")
    data.setdefault("description", "")
    data.setdefault("category_id", None)
    with db.conn() as c:
        cur = c.execute("INSERT INTO recurring (owner, kind, amount, currency, category_id, description, day, next_on) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (owner(req), data["kind"], data["amount"], data["currency"], data["category_id"],
                         data["description"], day, first_date(day).isoformat()))
    return 201, fetch(cur.lastrowid, owner(req))


@router.add("DELETE", "/v1/recurring/{id}", summary="Видалити регулярний платіж (уже додані операції лишаються)")
def delete_recurring(req):
    rid = int_id(req.params["id"])
    fetch(rid, owner(req))
    with db.conn() as c:
        c.execute("DELETE FROM recurring WHERE id=? AND owner=?", (rid, owner(req)))
    return 204, None
