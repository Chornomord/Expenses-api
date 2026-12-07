"""Мок API НБУ для локальних тестів (той самий формат JSON)."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

RATES = {"USD": ("Долар США", 41.25), "EUR": ("Євро", 44.10), "PLN": ("Злотий", 10.30)}


class H(BaseHTTPRequestHandler):
    down = False

    def log_message(self, *a):
        pass

    def do_GET(self):
        if H.down:
            self.send_response(503); self.end_headers(); return
        q = parse_qs(urlsplit(self.path).query)
        d = q.get("date", ["20261207"])[0]
        body = [{"r030": i, "txt": t, "rate": r, "cc": c, "exchangedate": f"{d[6:]}.{d[4:6]}.{d[:4]}"}
                for i, (c, (t, r)) in enumerate(RATES.items())]
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


def serve(port=8099):
    HTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    serve()
