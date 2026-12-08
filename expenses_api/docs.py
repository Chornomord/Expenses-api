"""Карта ендпоінтів. Будується автоматично з маршрутизатора, тому
завжди відповідає коду: новий ендпоінт одразу з'являється тут."""
from .server import router
from .version import GIT, VERSION


def describe():
    out = []
    for r in router.routes:
        out.append({"method": r.method, "path": r.pattern, "auth": "public" if r.public else "X-API-Key",
                    "kind": r.kind, "description": r.summary})
    return out


@router.add("GET", "/endpoints", public=True, summary="Карта всіх ендпоінтів з описом")
def endpoints(req):
    items = describe()
    return 200, {"service": "Expenses API", "version": VERSION, "git": GIT["short"],
                 "base_url": "https://api.yan-chornomord.politechlinux.webuniverseua.com",
                 "auth": "Header X-API-Key: <key> or Authorization: Bearer <session> (POST /v1/auth/login); missing/invalid -> 401; over limit -> 429",
                 "main_count": sum(1 for e in items if e["kind"] == "main"),
                 "endpoints": items}


@router.add("GET", "/openapi.json", public=True, summary="Специфікація OpenAPI 3.0")
def openapi(req):
    paths = {}
    for e in describe():
        p = e["path"]
        op = {"summary": e["description"], "responses": {"200": {"description": "OK"}}}
        params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string"}}
                  for n in __import__("re").findall(r"\{(\w+)\}", p)]
        if params:
            op["parameters"] = params
        if e["auth"] != "public":
            op["security"] = [{"ApiKey": []}]
            op["responses"].update({"401": {"description": "missing or invalid API key"},
                                    "429": {"description": "rate limit exceeded"}})
        paths.setdefault(p, {})[e["method"].lower()] = op
    return 200, {"openapi": "3.0.3",
                 "info": {"title": "Expenses API", "version": VERSION},
                 "servers": [{"url": "https://api.yan-chornomord.politechlinux.webuniverseua.com"}],
                 "components": {"securitySchemes": {"ApiKey": {"type": "apiKey", "in": "header", "name": "X-API-Key"}}},
                 "paths": paths}
