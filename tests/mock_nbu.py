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
        if "start" in q:   # курс за період: по одному запису на день
            from datetime import date, timedelta
            s, e = (date(int(x[:4]), int(x[4:6]), int(x[6:])) for x in (q["start"][0], q["end"][0]))
            code = q["valcode"][0].upper()
            name, base = RATES[code]
            body = [{"cc": code, "txt": name, "rate": round(base + i * 0.01, 4),
                     "exchangedate": (s + timedelta(i)).strftime("%d.%m.%Y")} for i in range((e - s).days + 1)]
            return self._send(body)
        d = q.get("date", ["20261207"])[0]
        body = [{"r030": i, "txt": t, "rate": r, "cc": c, "exchangedate": f"{d[6:]}.{d[4:6]}.{d[:4]}"}
                for i, (c, (t, r)) in enumerate(RATES.items())]
        self._send(body)

    def _send(self, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


def serve(port=8099):
    HTTPServer(("127.0.0.1", port), H).serve_forever()


if __name__ == "__main__":
    serve()
