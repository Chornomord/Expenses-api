"""Карта ендпоінтів і специфікація OpenAPI.

Будуються автоматично з маршрутизатора, тому завжди відповідають коду:
новий ендпоінт одразу з'являється тут.

Одна адреса — два формати (content negotiation):
  * браузер (заголовок Accept: text/html) отримує сторінку з групами й описами;
  * програми (curl, Postman, Swagger) — JSON, як і раніше;
  * ?format=json — примусово JSON навіть у браузері.
"""
import base64
import html
import re
from pathlib import Path

from .server import router
from .version import GIT, VERSION

BASE_URL = "https://api.yan-chornomord.politechlinux.webuniverseua.com"

# (префікс шляху, назва групи, короткий опис) — порядок = порядок на сторінці
GROUPS = [
    (("/health", "/version", "/endpoints", "/openapi.json", "/rates/now"), "Службові",
     "Відкриті без входу: стан сервісу, версія, ця документація і курси для головної сторінки."),
    (("/v1/auth",), "Вхід і реєстрація",
     "Реєстрація і вхід за логіном та паролем. У відповідь — токен сесії на 30 днів."),
    (("/v1/me", "/v1/logs"), "Акаунт",
     "Дані поточного користувача: ім'я, день початку місяця, видалення акаунта, журнал запитів."),
    (("/v1/expenses",), "Операції",
     "Витрати й доходи. Валюта перераховується в гривні за курсом НБУ на дату операції."),
    (("/v1/categories",), "Категорії", "Категорії з кольором і місячним лімітом (бюджетом)."),
    (("/v1/recurring",), "Регулярні платежі",
     "Підписки, оренда, зарплата: сервер сам додає операцію щомісяця у вказане число."),
    (("/v1/stats", "/v1/budgets"), "Статистика і бюджети",
     "Підсумки по категоріях, днях і місяцях, порівняння з минулим місяцем, прогрес бюджетів."),
    (("/v1/rates", "/v1/convert", "/v1/conversions"), "Курси і конвертація",
     "Офіційні курси НБУ з кешем, графік курсу, конвертер і збережені конвертації."),
    (("/v1/export", "/v1/import"), "Експорт та імпорт", "CSV для Excel і імпорт виписок банків."),
    (("/v1/admin",), "Адміністрування",
     "Лише для адміністратора: користувачі, їхня активність і загальна статистика."),
]


def group_of(path):
    for prefixes, name, _ in GROUPS:
        if path.startswith(prefixes):
            return name
    return "Інше"


def access_of(route):
    if route.public:
        return "public"
    return "admin" if route.pattern.startswith("/v1/admin") else "user"


ACCESS = {"public": "Без входу", "user": "Потрібен вхід", "admin": "Лише адмін"}


def describe():
    return [{"method": r.method, "path": r.pattern, "access": access_of(r), "group": group_of(r.pattern),
             "auth": "public" if r.public else "Authorization: Bearer <session> or X-API-Key",
             "kind": r.kind, "description": r.summary} for r in router.routes]


def wants_html(req):
    if req.query.get("format") == "json":
        return False
    return "text/html" in req.h.headers.get("Accept", "")


# ---------- JSON ----------

def endpoints_json():
    items = describe()
    return {"service": "Expenses API", "version": VERSION, "git": GIT["short"], "base_url": BASE_URL,
            "auth": "Header Authorization: Bearer <session> (POST /v1/auth/login) or X-API-Key: <key>; "
                    "missing/invalid -> 401; over limit -> 429; admin only -> 403",
            "main_count": sum(1 for e in items if e["kind"] == "main"),
            "groups": [{"name": n, "description": d} for _, n, d in GROUPS],
            "endpoints": items}


def openapi_json():
    paths = {}
    for e in describe():
        p = e["path"]
        op = {"tags": [e["group"]], "summary": e["description"], "responses": {"200": {"description": "OK"}}}
        if e["method"] == "POST":
            op["responses"] = {"201": {"description": "Created"}, "200": {"description": "OK"}}
        if e["method"] == "DELETE":
            op["responses"] = {"204": {"description": "Deleted"}}
        params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}}
                  for n in re.findall(r"\{(\w+)\}", p)]
        if params:
            op["parameters"] = params
            op["responses"]["404"] = {"description": "Not found"}
        if e["method"] in ("POST", "PUT"):
            op["requestBody"] = {"content": {"application/json": {"schema": {"type": "object"}}}}
            op["responses"]["400"] = {"description": "Validation error"}
        if e["access"] != "public":
            op["security"] = [{"Session": []}, {"ApiKey": []}]
            op["responses"].update({"401": {"description": "Not logged in or invalid key"},
                                    "429": {"description": "Rate limit exceeded"}})
        if e["access"] == "admin":
            op["responses"]["403"] = {"description": "Admin only"}
        paths.setdefault(p, {})[e["method"].lower()] = op
    return {"openapi": "3.0.3",
            "info": {"title": "Expenses API", "version": VERSION,
                     "description": "Облік витрат і доходів з курсами НБУ. Курсовий проєкт, Чорноморд Ян, КІСК-11."},
            "servers": [{"url": BASE_URL}, {"url": "https://api.expenses.chornomord.com"}],
            "tags": [{"name": n, "description": d} for _, n, d in GROUPS],
            "components": {"securitySchemes": {
                "Session": {"type": "http", "scheme": "bearer", "description": "Токен з POST /v1/auth/login"},
                "ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}},
            "paths": paths}


# ---------- HTML ----------

def _logo():
    try:
        svg = (Path(__file__).resolve().parent.parent / "web" / "icon.svg").read_bytes()
        return "data:image/svg+xml;base64," + base64.b64encode(svg).decode()
    except OSError:
        return ""


CSS = """
:root{color-scheme:light;--bg:#f6f7f9;--fg:#1d1d1f;--card:#fff;--soft:#f0f2f5;--b:#8883;--mut:#6e6e76;--acc:#2f80ed;
--get:#1e9e5a;--post:#2f80ed;--put:#d58a00;--del:#c0392b}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#141518;--fg:#e8e8ea;--card:#1c1d21;--soft:#25262b;--b:#fff2;
--mut:#9a9aa2;--acc:#4b93f2;--get:#3ec37b;--post:#4b93f2;--put:#f0b443;--del:#ef6b5b}}
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,system-ui,sans-serif;line-height:1.45;background:var(--bg);color:var(--fg)}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1000px;margin:0 auto;padding:28px 24px 40px}
.top{display:flex;align-items:center;gap:14px;flex-wrap:wrap}.top img{width:44px;height:44px;border-radius:11px}
h1{font-size:24px;margin:0}.lead{color:var(--mut);margin:6px 0 0}
.links{margin-left:auto;display:flex;gap:8px;flex-wrap:wrap}
.btn{border:1px solid var(--b);background:var(--card);border-radius:8px;padding:6px 12px;font-size:14px;color:var(--fg)}
.info{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:22px 0}
.card{background:var(--card);border:1px solid var(--b);border-radius:14px;padding:14px 16px;min-width:0}
.card .l{font-size:12px;color:var(--mut);text-transform:uppercase;letter-spacing:.03em}
.card .v{font-weight:600;margin-top:4px;overflow-wrap:anywhere}.card .h{font-size:13px;color:var(--mut);margin-top:2px;overflow-wrap:anywhere}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.92em}
.toc{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px}.toc a{font-size:13px;border:1px solid var(--b);border-radius:99px;padding:4px 11px;color:var(--fg);background:var(--card)}
section{background:var(--card);border:1px solid var(--b);border-radius:14px;padding:18px 18px 8px;margin-bottom:14px;scroll-margin-top:12px}
h2{font-size:17px;margin:0;display:flex;align-items:center;gap:8px}h2 .n{font-size:12px;color:var(--mut);font-weight:500;background:var(--soft);border-radius:99px;padding:1px 8px}
.gd{color:var(--mut);font-size:14px;margin:4px 0 10px}
.ep{display:grid;grid-template-columns:64px minmax(0,1fr) auto;gap:4px 12px;align-items:baseline;padding:10px 0;border-top:1px solid var(--b)}
.m{font:600 11px ui-monospace,Menlo,monospace;text-align:center;border-radius:6px;padding:3px 0;color:#fff}
.GET{background:var(--get)}.POST{background:var(--post)}.PUT{background:var(--put)}.DELETE{background:var(--del)}
.p{font-family:ui-monospace,Menlo,monospace;font-size:14px;font-weight:600;overflow-wrap:anywhere}
.p i{font-style:normal;color:var(--acc)}
.d{grid-column:2/4;color:var(--mut);font-size:14px;overflow-wrap:anywhere}
.acc{font-size:12px;border-radius:99px;padding:1px 9px;white-space:nowrap;background:var(--soft);color:var(--mut)}
.acc.public{color:var(--get)}.acc.admin{color:var(--del)}
.codes{grid-column:2/4;display:flex;gap:5px;flex-wrap:wrap;margin-top:2px}
.codes span{font:12px ui-monospace,Menlo,monospace;border:1px solid var(--b);border-radius:5px;padding:0 6px;color:var(--mut)}
.codes b{font-weight:600;color:var(--fg)}
footer{text-align:center;color:var(--mut);font-size:13px;margin-top:22px}
@media(max-width:760px){.info{grid-template-columns:repeat(2,minmax(0,1fr))}.links{margin-left:0;width:100%}
.ep{grid-template-columns:56px minmax(0,1fr)}.acc{grid-column:2;justify-self:start}.d,.codes{grid-column:1/3}}
"""


def _path_html(p):
    return re.sub(r"\{(\w+)\}", r"<i>{\1}</i>", html.escape(p))


def _page(title, lead, info, body, links):
    e = html.escape
    cards = "".join(f'<div class="card"><div class="l">{e(l)}</div><div class="v">{v}</div><div class="h">{e(h)}</div></div>'
                    for l, v, h in info)
    btns = "".join(f'<a class="btn" href="{e(u)}">{e(t)}</a>' for t, u in links)
    return f"""<!DOCTYPE html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(title)} — Expenses API</title>
<link rel="icon" href="{_logo()}"><style>{CSS}</style></head><body><div class="wrap">
<div class="top"><img src="{_logo()}" alt=""><div><h1>{e(title)}</h1><p class="lead">{e(lead)}</p></div>
<div class="links">{btns}</div></div>
<div class="info">{cards}</div>{body}
<footer>Expenses API {e(VERSION)} · commit {e(GIT["short"])} · Чорноморд Ян, КІСК-11 ·
Національний університет «Львівська політехніка», 2026</footer></div></body></html>"""


def _grouped(items):
    order = [n for _, n, _ in GROUPS] + ["Інше"]
    desc = {n: d for _, n, d in GROUPS}
    by = {}
    for it in items:
        by.setdefault(it["group"], []).append(it)
    return [(n, desc.get(n, ""), by[n]) for n in order if n in by]


def _toc(groups):
    return '<nav class="toc">' + "".join(
        f'<a href="#g{i}">{html.escape(n)} · {len(eps)}</a>' for i, (n, _, eps) in enumerate(groups)) + "</nav>"


def _info():
    return [("Адреса", f"<code>{html.escape(BASE_URL.replace('https://', ''))}</code>", "також api.expenses.chornomord.com"),
            ("Версія", f"{html.escape(VERSION)} · <code>{html.escape(GIT['short'])}</code>", "коміт git на сервері"),
            ("Вхід", "<code>Authorization: Bearer</code>", "токен з /v1/auth/login або X-API-Key"),
            ("Ліміти", "300 запитів/хв", "понад ліміт — 429 і Retry-After")]


def endpoints_html():
    e = html.escape
    items = describe()
    groups = _grouped(items)
    body = _toc(groups) + "".join(
        f'<section id="g{i}"><h2>{e(n)} <span class="n">{len(eps)}</span></h2><p class="gd">{e(d)}</p>' + "".join(
            f'<div class="ep"><span class="m {x["method"]}">{x["method"]}</span><span class="p">{_path_html(x["path"])}</span>'
            f'<span class="acc {x["access"]}">{ACCESS[x["access"]]}</span><span class="d">{e(x["description"])}</span></div>'
            for x in eps) + "</section>"
        for i, (n, d, eps) in enumerate(groups))
    return _page("Ендпоінти", f"Карта всіх {len(items)} адрес API. Будується автоматично з коду, тому завжди актуальна.",
                 _info(), body, [("OpenAPI", "/openapi.json"), ("JSON", "/endpoints?format=json")])


def openapi_html():
    e = html.escape
    spec = openapi_json()
    items = []
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            items.append({"method": method.upper(), "path": path, "group": op["tags"][0], "op": op,
                          "access": "public" if "security" not in op else ("admin" if "403" in op["responses"] else "user")})
    groups = _grouped(items)

    def codes(op):
        return "".join(f'<span><b>{c}</b> {e(r["description"])}</span>' for c, r in sorted(op["responses"].items()))

    body = _toc(groups) + "".join(
        f'<section id="g{i}"><h2>{e(n)} <span class="n">{len(eps)}</span></h2><p class="gd">{e(d)}</p>' + "".join(
            f'<div class="ep"><span class="m {x["method"]}">{x["method"]}</span><span class="p">{_path_html(x["path"])}</span>'
            f'<span class="acc {x["access"]}">{ACCESS[x["access"]]}</span><span class="d">{e(x["op"]["summary"])}'
            f'{" · тіло JSON" if "requestBody" in x["op"] else ""}</span><span class="codes">{codes(x["op"])}</span></div>'
            for x in eps) + "</section>"
        for i, (n, d, eps) in enumerate(groups))
    info = [("Стандарт", "OpenAPI 3.0.3", "машиночитний опис API"),
            ("Для чого", "Swagger, Postman", "імпорт і генерація клієнтів"),
            ("Вхід", "Bearer або X-API-Key", "дві схеми безпеки"),
            ("Операцій", str(len(items)), "у групах нижче — з кодами відповідей")]
    return _page("Специфікація OpenAPI",
                 "Опис API у стандарті OpenAPI: які є адреси, які коди відповідей і як увійти. "
                 "Програми отримують його як JSON за цією ж адресою.",
                 info, body, [("Ендпоінти", "/endpoints"), ("Завантажити JSON", "/openapi.json?format=json")])


HTML = {"Content-Type": "text/html; charset=utf-8"}


@router.add("GET", "/endpoints", public=True, summary="Карта всіх ендпоінтів з описом (у браузері — сторінка)")
def endpoints(req):
    return (200, endpoints_html(), HTML) if wants_html(req) else (200, endpoints_json())


@router.add("GET", "/openapi.json", public=True, summary="Специфікація OpenAPI 3.0 (у браузері — сторінка)")
def openapi(req):
    return (200, openapi_html(), HTML) if wants_html(req) else (200, openapi_json())
