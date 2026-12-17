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
import urllib.parse
import urllib.request
from http.server import HTTPServer, ThreadingHTTPServer

TMP = tempfile.mkdtemp()
os.environ.update(EXP_DB=os.path.join(TMP, "t.db"), EXP_LOG=os.path.join(TMP, "t.log"),
                  EXP_NBU_URL="http://127.0.0.1:18099/x", EXP_NBU_HIST_URL="http://127.0.0.1:18099/h", EXP_NBU_TIMEOUT="1",
                  EXP_PBKDF2_ITER="1000", EXP_LOGIN_LIMIT="1000", EXP_REGISTER_LIMIT="1000",
                  EXP_KEY_FILE=os.path.join(TMP, "secret.key"))

from expenses_api import auth, crypto, db  # noqa: E402
from expenses_api import server  # noqa: E402
from expenses_api import account, auth_api, categories, conversions, docs, expenses, rates_api, recurring, stats, transfer, admin  # noqa: E402,F401
from tests import mock_nbu  # noqa: E402

BASE = "http://127.0.0.1:18001"


def call(method, path, body=None, key=None, token=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("X-API-Key", key)
    if token:
        req.add_header("Authorization", "Bearer " + token)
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

    # --- логін і пароль
    def test_login_flow(self):
        k = auth.create_key("login-user", rate_limit=1000)
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "user1", "password": "secret-pass"}, k)[0], 200)
        s, b, _ = call("POST", "/v1/auth/login", {"username": "USER1", "password": "secret-pass"})
        self.assertEqual(s, 200)
        tok = b["token"]
        s, me, _ = call("GET", "/v1/me", token=tok)
        self.assertEqual((s, me["username"], me["auth_via"]), (200, "user1", "session"))
        self.assertEqual(call("POST", "/v1/auth/logout", token=tok)[0], 204)
        self.assertEqual(call("GET", "/v1/me", token=tok)[0], 401)

    def test_login_does_not_reveal_accounts(self):
        k = auth.create_key("reveal", rate_limit=1000)
        call("PUT", "/v1/auth/credentials", {"username": "known", "password": "secret-pass"}, k)
        wrong = call("POST", "/v1/auth/login", {"username": "known", "password": "bad-pass-1"})
        unknown = call("POST", "/v1/auth/login", {"username": "nobody", "password": "bad-pass-1"})
        self.assertEqual((wrong[0], wrong[1]), (unknown[0], unknown[1]))
        self.assertEqual(wrong[0], 401)

    def test_credentials_validation_and_conflict(self):
        k1, k2 = auth.create_key("c1"), auth.create_key("c2")
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "with space", "password": "secret-pass"}, k1)[0], 400)
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "taken", "password": "abc"}, k1)[0], 400)
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "taken", "password": "secret-pass"}, k1)[0], 200)
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "taken", "password": "secret-pass"}, k2)[0], 409)

    # --- конвертації і статистика по місяцях
    def test_conversions_crud(self):
        s, c, _ = call("POST", "/v1/conversions", {"amount": 100, "from": "USD", "to": "UAH"}, self.key)
        self.assertEqual((s, c["result"]), (201, 4125.0))
        self.assertIn(c["id"], [x["id"] for x in call("GET", "/v1/conversions", key=self.key)[1]])
        self.assertEqual(call("DELETE", f"/v1/conversions/{c['id']}", key=self.other)[0], 404)
        self.assertEqual(call("DELETE", f"/v1/conversions/{c['id']}", key=self.key)[0], 204)

    def test_stats_month_and_colors(self):
        k = auth.create_key("stats-month", rate_limit=1000)
        cat = call("POST", "/v1/categories", {"name": "Кава", "color": "#123abc"}, k)[1]
        call("POST", "/v1/expenses", {"amount": 50, "category_id": cat["id"], "spent_on": "2026-11-10"}, k)
        call("POST", "/v1/expenses", {"amount": 70, "category_id": cat["id"], "spent_on": "2026-10-10"}, k)
        s, b, _ = call("GET", "/v1/stats/summary?month=2026-11", key=k)
        self.assertEqual((s, b["total"], b["by_category"][0]["color"]), (200, 50.0, "#123abc"))
        self.assertEqual(call("GET", "/v1/stats/summary?month=2026-13", key=k)[0], 400)

    def test_short_credentials_allowed(self):
        k = auth.create_key("short")
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "я", "password": "1234"}, k)[0], 200)
        self.assertEqual(call("POST", "/v1/auth/login", {"username": "Я", "password": "1234"})[0], 200)

    def test_register_creates_separate_accounts(self):
        s, a, _ = call("POST", "/v1/auth/register", {"username": "reg1", "password": "1111"})
        self.assertEqual((s, a["name"]), (201, "reg1"))
        s, b, _ = call("POST", "/v1/auth/register", {"username": "reg2", "password": "2222", "name": "Друг"})
        self.assertEqual(s, 201)
        self.assertEqual(call("POST", "/v1/auth/register", {"username": "REG1", "password": "3333"})[0], 409)
        self.assertEqual(call("POST", "/v1/auth/register", {"username": "a b", "password": "3333"})[0], 400)
        call("POST", "/v1/expenses", {"amount": 10}, token=a["token"])
        call("PUT", "/v1/me", {"name": "Ян"}, token=a["token"])
        me2 = call("GET", "/v1/me", token=b["token"])[1]
        self.assertEqual((me2["username"], me2["name"]), ("reg2", "Друг"))
        self.assertEqual(call("GET", "/v1/expenses", token=b["token"])[1]["total"], 0)
        self.assertEqual(call("POST", "/v1/auth/login", {"username": "reg1", "password": "1111"})[0], 200)

    def test_forbidden_usernames(self):
        for bad in ("z", "Z", "zov", "ZOV", "v", "Zzz", "z_v", "СВО", "Z!"):
            s, b, _ = call("POST", "/v1/auth/register", {"username": bad, "password": "1234"})
            self.assertEqual((s, b["error"]), (400, "username is not allowed"), bad)
        k = auth.create_key("forbid")
        self.assertEqual(call("PUT", "/v1/auth/credentials", {"username": "Z", "password": "1234"}, k)[0], 400)
        for ok in ("zoya", "vova", "zakhar", "Ян"):
            self.assertEqual(call("POST", "/v1/auth/register", {"username": ok, "password": "1234"})[0], 201, ok)

    def test_users_local_date_ahead_of_server(self):
        from datetime import date, timedelta
        t = self.user("tz-user")
        # найпізніша дата, що вже настала десь на Землі (напр. у Києві вже 14-те, а на сервері в UTC ще 13-те)
        tomorrow = expenses.latest_date().isoformat()
        s, e, _ = call("POST", "/v1/expenses", {"amount": 10, "currency": "USD", "spent_on": tomorrow}, token=t)
        self.assertEqual((s, e["spent_on"], e["amount_uah"]), (201, tomorrow, 412.5))
        far = (expenses.latest_date() + timedelta(days=1)).isoformat()
        self.assertEqual(call("POST", "/v1/expenses", {"amount": 10, "spent_on": far}, token=t)[0], 400)

    def test_month_start_day(self):
        """Місяць «від зарплати до зарплати»: з 25-го по 24-те; в інших користувачів — календарний."""
        t = self.user("salary-user")
        self.assertEqual(call("GET", "/v1/me", token=t)[1]["month_start"], 1)
        self.assertEqual(call("PUT", "/v1/me", {"month_start": 29}, token=t)[0], 400)
        self.assertEqual(call("PUT", "/v1/me", {"month_start": 25}, token=t)[1], {"month_start": 25})
        for d, a, k in (("2026-11-24", 10, "expense"), ("2026-11-25", 1000, "income"),
                        ("2026-11-25", 20, "expense"), ("2026-12-10", 30, "expense")):
            call("POST", "/v1/expenses", {"amount": a, "kind": k, "spent_on": d}, token=t)
        s = call("GET", "/v1/stats/summary?month=2026-12", token=t)[1]
        self.assertEqual((s["total"], s["income"], s["period"]), (50.0, 1000.0, {"from": "2026-11-25", "to": "2026-12-24"}))
        self.assertEqual(s["prev_total"], 10.0)                       # 24.11 — це вже «листопад»
        months = {m["month"]: m["total"] for m in call("GET", "/v1/stats/monthly", token=t)[1]["months"]}
        self.assertEqual(months, {"2026-11": 10.0, "2026-12": 50.0})
        d = call("GET", "/v1/stats/daily?month=2026-12", token=t)[1]
        self.assertEqual((d["days"][0]["date"], d["days"][-1]["date"], len(d["days"])), ("2026-11-25", "2026-12-24", 30))
        # інший користувач — звичайний календарний місяць
        t2 = self.user("calendar-user")
        call("POST", "/v1/expenses", {"amount": 5, "spent_on": "2026-11-25"}, token=t2)
        self.assertEqual(call("GET", "/v1/stats/summary?month=2026-11", token=t2)[1]["total"], 5.0)

    def test_admin_panel(self):
        t = self.user("plain-user")
        self.assertEqual(call("GET", "/v1/admin/users", token=t)[0], 403)
        self.assertEqual(call("GET", "/v1/admin/stats", token=t)[0], 403)
        self.assertFalse(call("GET", "/v1/me", token=t)[1]["is_admin"])
        adm = self.user("boss")
        with db.conn() as c:
            c.execute("UPDATE api_keys SET is_admin = 1 WHERE id = (SELECT key_id FROM credentials WHERE username_idx = ?)",
                      (crypto.blind_index("boss"),))
        self.assertTrue(call("GET", "/v1/me", token=adm)[1]["is_admin"])
        call("POST", "/v1/expenses", {"amount": 5}, token=t)
        s, u, _ = call("GET", "/v1/admin/users", token=adm)
        self.assertEqual(s, 200)
        me = next(x for x in u["items"] if x["username"] == "plain-user")
        self.assertEqual((me["status"], me["operations"], me["sessions"]), ("online", 1, 1))
        self.assertNotIn("description", me)                       # вмісту операцій адмін не бачить
        st = call("GET", "/v1/admin/stats", token=adm)[1]
        self.assertGreaterEqual(st["online"], 2)
        self.assertEqual(len(st["daily_active"]), 14)

    def test_change_name(self):
        k = auth.create_key("old-name", rate_limit=1000)
        self.assertEqual(call("PUT", "/v1/me", {"name": "  Ян   Чорноморд "}, k)[1], {"name": "Ян Чорноморд"})
        self.assertEqual(call("GET", "/v1/me", key=k)[1]["name"], "Ян Чорноморд")
        self.assertEqual(call("PUT", "/v1/me", {"name": "   "}, k)[0], 400)
        self.assertEqual(call("PUT", "/v1/me", {"name": "x" * 61}, k)[0], 400)

    # --- 1.6.0: бюджети, доходи, пошук, регулярні, статистика, курси, CSV, акаунт
    def user(self, name):
        s, b, _ = call("POST", "/v1/auth/register", {"username": name, "password": "1234"})
        self.assertEqual(s, 201)
        return b["token"]

    def test_income_balance_and_search(self):
        t = self.user("inc-user")
        m = time.strftime("%Y-%m")
        call("POST", "/v1/expenses", {"amount": 1000, "kind": "income", "description": "Зарплата"}, token=t)
        call("POST", "/v1/expenses", {"amount": 300, "description": "Продукти АТБ"}, token=t)
        self.assertEqual(call("POST", "/v1/expenses", {"amount": 1, "kind": "gift"}, token=t)[0], 400)
        s = call("GET", f"/v1/stats/summary?month={m}", token=t)[1]
        self.assertEqual((s["total"], s["income"], s["balance"]), (300.0, 1000.0, 700.0))
        self.assertEqual(call("GET", "/v1/expenses?kind=income", token=t)[1]["total"], 1)
        found = call("GET", "/v1/expenses?q=" + urllib.parse.quote("атб"), token=t)[1]
        self.assertEqual((found["total"], found["items"][0]["description"]), (1, "Продукти АТБ"))

    def test_budgets_and_compare(self):
        t = self.user("budget-user")
        cat = call("POST", "/v1/categories", {"name": "Їжа", "budget": 500}, token=t)[1]
        self.assertEqual(cat["budget"], 500.0)
        call("POST", "/v1/expenses", {"amount": 400, "category_id": cat["id"], "spent_on": "2026-11-05"}, token=t)
        call("POST", "/v1/expenses", {"amount": 200, "category_id": cat["id"], "spent_on": "2026-10-05"}, token=t)
        b = call("GET", "/v1/budgets?month=2026-11", token=t)[1]["items"][0]
        self.assertEqual((b["spent"], b["budget"], b["percent"]), (400.0, 500.0, 80))
        s = call("GET", "/v1/stats/summary?month=2026-11", token=t)[1]
        self.assertEqual((s["prev_total"], s["change_pct"], s["by_category"][0]["change_pct"]), (200.0, 100, 100))
        d = call("GET", "/v1/stats/daily?month=2026-11", token=t)[1]["days"]
        self.assertEqual((len(d), d[4]["total"]), (30, 400.0))
        self.assertEqual(call("PUT", f"/v1/categories/{cat['id']}", {"budget": None}, token=t)[1]["budget"], None)
        self.assertEqual(call("PUT", f"/v1/categories/{cat['id']}", {"budget": -5}, token=t)[0], 400)

    def test_recurring(self):
        from datetime import date, timedelta
        t = self.user("rec-user")
        self.assertEqual(call("POST", "/v1/recurring", {"amount": 99, "day": 40}, token=t)[0], 400)
        s, r, _ = call("POST", "/v1/recurring", {"amount": 99, "day": 1, "description": "Netflix"}, token=t)
        self.assertEqual(s, 201)
        # імітуємо, що дата настала два місяці тому: мають з'явитися 3 записи
        start = (date.today().replace(day=1) - timedelta(days=40)).replace(day=1)
        with db.conn() as c:
            c.execute("UPDATE recurring SET next_on=? WHERE id=?", (start.isoformat(), r["id"]))
        items = call("GET", "/v1/expenses", token=t)[1]["items"]
        self.assertEqual(len(items), 3)
        self.assertTrue(all(i["description"] == "Netflix" and i["recurring_id"] == r["id"] for i in items))
        self.assertEqual(len(call("GET", "/v1/expenses", token=t)[1]["items"]), 3)   # не дублюються
        self.assertGreater(call("GET", "/v1/recurring", token=t)[1][0]["next_on"], date.today().isoformat())
        self.assertEqual(call("DELETE", f"/v1/recurring/{r['id']}", token=t)[0], 204)

    def test_public_rates_now(self):
        s, b, _ = call("GET", "/rates/now")
        self.assertEqual((s, b["rates"]["USD"], b["refresh_minutes"]), (200, 41.25, 60))
        self.assertRegex(b["fetched_at"], r"^\d{4}-\d\d-\d\dT")
        self.assertEqual(len(b["previous"]), 2)

    def test_rate_history(self):
        s, h, _ = call("GET", "/v1/rates/history?currency=USD&days=10", key=self.key)
        self.assertEqual((s, len(h["points"]), h["min"]), (200, 10, 41.25))
        self.assertEqual(call("GET", "/v1/rates/history?currency=UAH", key=self.key)[0], 400)

    def test_export_import_csv(self):
        t = self.user("csv-user")
        cat = call("POST", "/v1/categories", {"name": "Кава"}, token=t)[1]
        call("POST", "/v1/expenses", {"amount": 55.5, "category_id": cat["id"], "description": "Лате", "spent_on": "2026-11-01"}, token=t)
        req = urllib.request.Request(BASE + "/v1/export.csv", headers={"Authorization": "Bearer " + t})
        with urllib.request.urlopen(req) as r:
            text = r.read().decode()
            self.assertIn("text/csv", r.headers["Content-Type"])
        self.assertIn("2026-11-01;Витрата;55,50;UAH;Кава;Лате", text)
        # повторний імпорт власного експорту — лише дублікати
        res = call("POST", "/v1/import", {"csv": text}, token=t)[1]
        self.assertEqual((res["imported"], res["skipped_duplicates"]), (0, 1))
        mono = ('"Дата i час операції","Деталі операції","MCC","Сума в валюті картки (UAH)","Сума в валюті операції","Валюта"\n'
                '"03.11.2026 10:15:00","Сільпо","5411","-250.40","-250.40","UAH"\n'
                '"04.11.2026 09:00:00","Зарплата","4829","15000.00","15000.00","UAH"\n'
                '"05.11.2026 09:00:00","Зламаний","4829","abc","abc","UAH"\n')
        res = call("POST", "/v1/import", {"csv": mono}, token=t)[1]
        self.assertEqual((res["imported"], res["errors_total"]), (2, 1))
        inc = call("GET", "/v1/expenses?kind=income", token=t)[1]["items"]
        self.assertEqual((inc[0]["amount"], inc[0]["description"]), (15000.0, "Зарплата"))

    def test_password_change_and_delete_account(self):
        t = self.user("acc-user")
        self.assertEqual(call("PUT", "/v1/auth/password", {"old_password": "bad", "new_password": "5678"}, token=t)[0], 403)
        self.assertEqual(call("PUT", "/v1/auth/password", {"old_password": "1234", "new_password": "5678"}, token=t)[0], 204)
        self.assertEqual(call("GET", "/v1/me", token=t)[0], 200)   # поточна сесія лишається
        self.assertEqual(call("POST", "/v1/auth/login", {"username": "acc-user", "password": "5678"})[0], 200)
        self.assertEqual(call("DELETE", "/v1/me", {"password": "1234"}, token=t)[0], 403)
        self.assertEqual(call("DELETE", "/v1/me", {"password": "5678"}, token=t)[0], 204)
        self.assertEqual(call("GET", "/v1/me", token=t)[0], 401)
        self.assertEqual(call("POST", "/v1/auth/login", {"username": "acc-user", "password": "5678"})[0], 401)
        self.assertEqual(call("POST", "/v1/auth/register", {"username": "acc-user", "password": "1234"})[0], 201)

    # --- шифрування в базі
    def test_data_encrypted_at_rest(self):
        k = auth.create_key("enc", rate_limit=1000)
        call("PUT", "/v1/auth/credentials", {"username": "secretuser", "password": "1234"}, k)
        cat = call("POST", "/v1/categories", {"name": "Таємна категорія"}, k)[1]
        e = call("POST", "/v1/expenses", {"amount": 5, "category_id": cat["id"], "description": "Таємний опис"}, k)[1]
        self.assertEqual((cat["name"], e["description"], e["category"]),
                         ("Таємна категорія", "Таємний опис", "Таємна категорія"))
        raw = open(os.environ["EXP_DB"], "rb").read() + b"".join(
            open(os.environ["EXP_DB"] + sfx, "rb").read() for sfx in ("-wal",) if os.path.exists(os.environ["EXP_DB"] + sfx))
        for secret in ("Таємна категорія", "Таємний опис", "secretuser"):
            self.assertNotIn(secret.encode(), raw)
        self.assertEqual(call("POST", "/v1/categories", {"name": "таємна КАТЕГОРІЯ"}, k)[0], 409)


if __name__ == "__main__":
    unittest.main()
