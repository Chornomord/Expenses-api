"""HTTP-сервер на стандартній бібліотеці Python."""
import json
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import config
from .router import Router
from .version import GIT, VERSION

router = Router()
STARTED = time.time()


class ApiError(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


class Request:
    def __init__(self, handler, params):
        self.h = handler
        self.method = handler.command
        parts = urlsplit(handler.path)
        self.path = parts.path.rstrip("/") or "/"
        self.query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        self.params = params
        self.headers = handler.headers
        self._body = None
        self.ip = handler.client_ip()

    def json(self):
        if self._body is None:
            n = int(self.headers.get("Content-Length") or 0)
            if n > (config.IMPORT_MAX_BYTES if self.path == "/v1/import" else 64_000):
                raise ApiError(413, "body too large")
            raw = self.h.rfile.read(n) if n else b""
            try:
                self._body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                raise ApiError(400, "invalid JSON body")
            if not isinstance(self._body, dict):
                raise ApiError(400, "JSON body must be an object")
        return self._body


# ---------- службові ендпоінти (публічні) ----------

@router.add("GET", "/health", public=True, summary="Чи працює сервіс")
def health(req):
    return 200, {"status": "ok", "uptime_s": int(time.time() - STARTED),
                 "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}


@router.add("GET", "/version", public=True, summary="Версія застосунку і git-коміт")
def version(req):
    return 200, {"version": VERSION, "git": GIT}


class Handler(BaseHTTPRequestHandler):
    server_version = "ExpensesAPI/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # тиша в stderr; власний лог — окремо
        pass

    def cors_headers(self):
        origin = self.headers.get("Origin")
        if origin and origin in config.ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key, Authorization")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Access-Control-Expose-Headers", "Content-Disposition")

    def respond(self, status, body=None, headers=None):
        self._status = status
        raw = isinstance(body, (bytes, str))     # файл (наприклад, CSV) віддаємо як є
        data = b"" if body is None else body.encode() if isinstance(body, str) else body if raw else \
            json.dumps(body, ensure_ascii=False, indent=2).encode()
        self.send_response(status)
        self.cors_headers()
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        if body is not None and not raw:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def client_ip(self):
        # За Nginx справжня адреса клієнта — у X-Real-IP
        return self.headers.get("X-Real-IP") or self.client_address[0]

    def dispatch(self):
        from . import ratelimit, reqlog
        t0 = time.perf_counter()
        path = urlsplit(self.path).path.rstrip("/") or "/"
        route, params = router.match(self.command, path)
        key = None
        self._extra = {}
        try:
            if route is None:
                if params:
                    raise ApiError(405, "method not allowed", allowed=sorted(set(params)))
                raise ApiError(404, "not found")
            req = Request(self, params)
            if not route.public:
                from .auth import authenticate
                key = authenticate(self.headers)
                req.key_id, req.key = key["id"], key
                ok, remaining, retry = ratelimit.check(key["id"], key["rate_limit"])
                self._extra = {"X-RateLimit-Limit": key["rate_limit"], "X-RateLimit-Remaining": remaining}
                if not ok:
                    self._extra["Retry-After"] = retry
                    raise ApiError(429, "rate limit exceeded", limit_per_min=key["rate_limit"],
                                   retry_after_s=retry)
            result = route.handler(req)
            status, body = result[0], result[1]
            headers = {**self._extra, **(result[2] if len(result) > 2 else {})}
            self.respond(status, body, headers)
        except ApiError as e:
            self.respond(e.status, {"error": e.message, **e.extra}, self._extra)
        except Exception:  # не віддаємо трейсбек клієнту
            self.respond(500, {"error": "internal server error"})
            import traceback; traceback.print_exc()
        finally:
            reqlog.write(key, self.command, self.path, getattr(self, "_status", 0),
                         (time.perf_counter() - t0) * 1000, self.client_ip())
            from . import db
            db.close()

    def do_OPTIONS(self):
        self.send_response(204)
        self.cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST = do_PUT = do_DELETE = dispatch


def run():
    from . import db, categories, expenses, rates_api, stats, account, docs, auth_api, conversions, recurring, transfer, admin  # noqa: F401  (реєструє маршрути)
    db.init()
    from .auth import dummy_hash
    dummy_hash()  # обчислити заздалегідь, щоб перший вхід не відрізнявся за часом
    srv = ThreadingHTTPServer((config.HOST, config.PORT), Handler)
    print(f"Expenses API {VERSION} ({GIT['short']}) on http://{config.HOST}:{config.PORT}", flush=True)
    srv.serve_forever()
