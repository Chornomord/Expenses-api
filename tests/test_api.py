"""Інтеграційні тести: справжній HTTP-сервер + мок НБУ.

Запуск:  python3 -m unittest -v
"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer, ThreadingHTTPServer

TMP = tempfile.mkdtemp()
os.environ.update(EXP_DB=os.path.join(TMP, "t.db"), EXP_LOG=os.path.join(TMP, "t.log"),
                  EXP_NBU_URL="http://127.0.0.1:18099/x", EXP_NBU_TIMEOUT="1")

from expenses_api import auth, db  # noqa: E402
from expenses_api import server  # noqa: E402
from expenses_api import account, categories, docs, expenses, rates_api, stats  # noqa: E402,F401
from tests import mock_nbu  # noqa: E402

BASE = "http://127.0.0.1:18001"


def call(method, path, body=None, key=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None), r.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw else None), e.headers


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.key = auth.create_key("tester", rate_limit=1000)
        cls.other = auth.create_key("other", rate_limit=1000)
        cls.limited = auth.create_key("limited", rate_limit=3)
        cls.nbu = HTTPServer(("127.0.0.1", 18099), mock_nbu.H)
        cls.api = ThreadingHTTPServer(("127.0.0.1", 18001), server.Handler)
        for s in (cls.nbu, cls.api):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        time.sleep(0.2)

    @classmethod
    def tearDownClass(cls):
        for s in (cls.api, cls.nbu):
            s.shutdown(); s.server_close()

    # --- службові
    def test_service_endpoints_are_public(self):
        for p in ("/health", "/version", "/endpoints"):
            self.assertEqual(call("GET", p)[0], 200, p)
        s, b, _ = call("GET", "/version")
        self.assertIn("version", b); self.assertIn("commit", b["git"])

    def test_at_least_10_main_endpoints(self):
        self.assertGreaterEqual(call("GET", "/endpoints")[1]["main_count"], 10)

    # --- автентифікація
    def test_auth_required(self):
        self.assertEqual(call("GET", "/v1/expenses")[0], 401)
        self.assertEqual(call("GET", "/v1/expenses", key="exp_wrong")[0], 401)
        self.assertEqual(call("GET", "/v1/expenses", key=self.key)[0], 200)

    def test_keys_are_isolated(self):
        s, c, _ = call("POST", "/v1/categories", {"name": "Тільки моя"}, self.key)
        self.assertEqual(s, 201)
        names = [x["name"] for x in call("GET", "/v1/categories", key=self.other)[1]]
        self.assertNotIn("Тільки моя", names)

    # --- CRUD
    def test_expense_crud_and_conversion(self):
        s, e, _ = call("POST", "/v1/expenses", {"amount": 10, "currency": "USD", "spent_on": "2026-12-01"}, self.key)
        self.assertEqual(s, 201)
        self.assertEqual(e["amount_uah"], 412.5)               # 10 * 41.25 з мока
        s, e2, _ = call("PUT", f"/v1/expenses/{e['id']}", {"amount": 20}, self.key)
        self.assertEqual(e2["amount_uah"], 825.0)
        self.assertEqual(call("GET", f"/v1/expenses/{e['id']}", key=self.key)[0], 200)
        self.assertEqual(call("DELETE", f"/v1/expenses/{e['id']}", key=self.key)[0], 204)
        self.assertEqual(call("GET", f"/v1/expenses/{e['id']}", key=self.key)[0], 404)

    def test_validation(self):
        self.assertEqual(call("POST", "/v1/expenses", {"amount": -5}, self.key)[0], 400)
        self.assertEqual(call("POST", "/v1/expenses", {"amount": 5, "currency": "XYZ"}, self.key)[0], 400)
        self.assertEqual(call("POST", "/v1/categories", {"name": ""}, self.key)[0], 400)

    # --- зовнішнє джерело
    def test_rates_and_convert(self):
        s, b, _ = call("GET", "/v1/convert?amount=100&from=USD&to=UAH", key=self.key)
        self.assertEqual((s, b["result"]), (200, 4125.0))

    def test_nbu_down_uses_cache(self):
        call("GET", "/v1/rates?date=2026-10-01", key=self.key)           # прогріти кеш
        mock_nbu.H.down = True
        try:
            s, b, _ = call("GET", "/v1/rates/USD?date=2026-10-02", key=self.key)
            self.assertEqual(s, 200); self.assertTrue(b["stale"])
        finally:
            mock_nbu.H.down = False

    # --- rate limit
    def test_rate_limit(self):
        codes = [call("GET", "/v1/me", key=self.limited)[0] for _ in range(5)]
        self.assertEqual(codes[:3], [200, 200, 200])
        self.assertEqual(codes[3], 429)

    def test_stats(self):
        call("POST", "/v1/expenses", {"amount": 100}, self.key)
        s, b, _ = call("GET", "/v1/stats/summary?currency=USD", key=self.key)
        self.assertEqual(s, 200); self.assertEqual(b["currency"], "USD")

    def test_top(self):
        call("POST", "/v1/expenses", {"amount": 999}, self.key)
        s, b, _ = call("GET", "/v1/stats/top?limit=1", key=self.key)
        self.assertEqual(s, 200)
        self.assertEqual(len(b), 1)
        
if __name__ == "__main__":
    unittest.main()
