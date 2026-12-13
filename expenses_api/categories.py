"""CRUD категорій витрат."""
import re
import sqlite3

from . import crypto, db
from .server import ApiError, router

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def owner(req):
    # Поки що один власник; після автентифікації тут буде id ключа.
    return getattr(req, "key_id", 0)


def validate(body, partial=False):
    out = {}
    if "name" in body or not partial:
        name = str(body.get("name", "")).strip()
        if not 1 <= len(name) <= 50:
            raise ApiError(400, "name: 1..50 characters required")
        out["name"] = name
    if "color" in body:
        if not COLOR.match(str(body["color"])):
            raise ApiError(400, "color: expected #RRGGBB")
        out["color"] = body["color"]
    if "budget" in body:          # місячний ліміт у гривнях; null або 0 — без ліміту
        b = body["budget"]
        try:
            b = None if b in (None, "", 0) else round(float(b), 2)
        except (TypeError, ValueError):
            raise ApiError(400, "budget: number or null")
        if b is not None and not 0 < b < 1e9:
            raise ApiError(400, "budget: must be > 0")
        out["budget"] = b
    return out


def plain(r):
    d = db.row(r)
    d["name"] = crypto.decrypt(d["name"], "category")
    return d


def get_or_404(cid, uid):
    r = db.conn().execute("SELECT id, name, color, budget FROM categories WHERE id=? AND owner=?", (cid, uid)).fetchone()
    if r is None:
        raise ApiError(404, "category not found")
    return plain(r)


@router.add("GET", "/v1/categories", summary="Список категорій")
def list_categories(req):
    rs = db.conn().execute("SELECT id, name, color, budget FROM categories WHERE owner=?", (owner(req),)).fetchall()
    # назви зашифровані, тому сортуємо вже після розшифрування
    return 200, sorted((plain(r) for r in rs), key=lambda c: c["name"].casefold())


@router.add("POST", "/v1/categories", summary="Створити категорію {name, color?, budget?}")
def create_category(req):
    data = validate(req.json())
    try:
        with db.conn() as c:
            cur = c.execute("INSERT INTO categories (owner, name, name_idx, color, budget) VALUES (?, ?, ?, ?, ?)",
                            (owner(req), crypto.encrypt(data["name"], "category"),
                             crypto.blind_index(owner(req), data["name"]), data.get("color", "#888888"),
                             data.get("budget")))
    except sqlite3.IntegrityError:
        raise ApiError(409, "category with this name already exists")
    return 201, get_or_404(cur.lastrowid, owner(req))


@router.add("PUT", "/v1/categories/{id}", summary="Змінити категорію {name?, color?, budget?}")
def update_category(req):
    cid = int_id(req.params["id"])
    get_or_404(cid, owner(req))
    data = validate(req.json(), partial=True)
    if "name" in data:
        data["name_idx"] = crypto.blind_index(owner(req), data["name"])
        data["name"] = crypto.encrypt(data["name"], "category")
    if data:
        sets = ", ".join(f"{k}=?" for k in data)
        try:
            with db.conn() as c:
                c.execute(f"UPDATE categories SET {sets} WHERE id=? AND owner=?",
                          (*data.values(), cid, owner(req)))
        except sqlite3.IntegrityError:
            raise ApiError(409, "category with this name already exists")
    return 200, get_or_404(cid, owner(req))


@router.add("DELETE", "/v1/categories/{id}", summary="Видалити категорію")
def delete_category(req):
    cid = int_id(req.params["id"])
    get_or_404(cid, owner(req))
    with db.conn() as c:
        c.execute("DELETE FROM categories WHERE id=? AND owner=?", (cid, owner(req)))
    return 204, None


def int_id(s):
    if not s.isdigit():
        raise ApiError(400, "id must be an integer")
    return int(s)
