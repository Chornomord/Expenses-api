"""Клієнт API Національного банку України.

GET {NBU_URL}?date=YYYYMMDD&json  ->  [{"cc": "USD", "txt": "...", "rate": 41.3, "exchangedate": "07.12.2026"}, ...]

Курси на кожну дату кешуються в таблиці rates: курс за минулу дату не
змінюється, тож НБУ опитуємо один раз на дату. Якщо НБУ недоступний —
віддаємо найсвіжіші курси з кешу з позначкою stale=true; якщо в кеші
нічого немає — 503.
"""
import json
import threading
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import config, db
from .server import ApiError

_lock = threading.Lock()


class NbuUnavailable(Exception):
    pass


def _download(d: date) -> list:
    url = f"{config.NBU_URL}?date={d:%Y%m%d}&json"
    req = urllib.request.Request(url, headers={"User-Agent": "ExpensesAPI/1.0 (student project)"})
    try:
        with urllib.request.urlopen(req, timeout=config.NBU_TIMEOUT) as r:
            data = json.load(r)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        raise NbuUnavailable(str(e))
    if not isinstance(data, list) or not data:
        raise NbuUnavailable("unexpected response")
    return data


def _cached(d: date):
    rs = db.conn().execute("SELECT code, name, rate FROM rates WHERE rate_date=? ORDER BY code",
                           (d.isoformat(),)).fetchall()
    return {r["code"]: {"name": r["name"], "rate": r["rate"]} for r in rs}


def rates_for(d: date) -> dict:
    """{"date", "source", "stale", "rates": {CODE: {name, rate}}} — UAH теж включено."""
    today = date.today()
    if d > today:
        raise ApiError(400, "date in the future")
    cache = _cached(d)
    # Сьогоднішні курси перевіряємо не частіше разу на годину
    fresh = bool(cache) and (d < today or _age_minutes(d) < 60)
    if fresh:
        return _result(d, cache, "cache", False)
    with _lock:
        try:
            data = _download(d)
        except NbuUnavailable as e:
            if cache:
                return _result(d, cache, "cache", True)
            last = db.conn().execute("SELECT MAX(rate_date) FROM rates WHERE rate_date<=?",
                                     (d.isoformat(),)).fetchone()[0]
            if last:
                return _result(date.fromisoformat(last), _cached(date.fromisoformat(last)), "cache", True,
                               requested=d)
            raise ApiError(503, "NBU API is unavailable and there is no cached data", detail=str(e))
        with db.conn() as c:
            c.executemany("INSERT OR REPLACE INTO rates (rate_date, code, name, rate) VALUES (?, ?, ?, ?)",
                          [(d.isoformat(), x["cc"], x["txt"], float(x["rate"])) for x in data if "cc" in x])
    return _result(d, _cached(d), "nbu", False)


def _age_minutes(d):
    r = db.conn().execute("SELECT MIN(fetched_at) FROM rates WHERE rate_date=?", (d.isoformat(),)).fetchone()[0]
    fetched = datetime.strptime(r, "%Y-%m-%dT%H:%M:%SZ")
    return (datetime.now(timezone.utc).replace(tzinfo=None) - fetched) / timedelta(minutes=1)


def _result(d, rates, source, stale, requested=None):
    rates = {"UAH": {"name": "Українська гривня", "rate": 1.0}, **rates}
    out = {"date": d.isoformat(), "source": source, "stale": stale, "rates": rates}
    if requested:
        out["requested_date"] = requested.isoformat()
    return out


_hist = {}   # (code, start, end) -> (час, точки) — кеш у пам'яті на годину


def history(code: str, start: date, end: date) -> list:
    """Курс однієї валюти за період одним запитом до НБУ:
    GET {NBU_HIST_URL}?start=YYYYMMDD&end=YYYYMMDD&valcode=usd&sort=exchangedate&order=asc&json
    -> [{"date": "YYYY-MM-DD", "rate": 41.3}, ...]"""
    key = (code, start, end)
    now = datetime.now(timezone.utc)
    if key in _hist and (end < date.today() or now - _hist[key][0] < timedelta(hours=1)):
        return _hist[key][1]
    url = (f"{config.NBU_HIST_URL}?start={start:%Y%m%d}&end={end:%Y%m%d}"
           f"&valcode={code.lower()}&sort=exchangedate&order=asc&json")
    req = urllib.request.Request(url, headers={"User-Agent": "ExpensesAPI/1.0 (student project)"})
    try:
        with urllib.request.urlopen(req, timeout=config.NBU_TIMEOUT * 2) as r:
            data = json.load(r)
        points = sorted({datetime.strptime(x["exchangedate"], "%d.%m.%Y").date().isoformat(): float(x["rate"])
                         for x in data if x.get("cc", "").upper() == code}.items())
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
        if key in _hist:
            return _hist[key][1]
        raise ApiError(503, "NBU API is unavailable", detail=str(e))
    if not points:
        raise ApiError(400, f"no rates for {code}")
    result = [{"date": d, "rate": r} for d, r in points]
    _hist[key] = (now, result)
    return result


def rate(code: str, d: date) -> tuple:
    """Курс валюти в гривнях на дату -> (rate, info)."""
    info = rates_for(d)
    code = code.upper()
    if code not in info["rates"]:
        raise ApiError(400, f"unknown currency {code}")
    return info["rates"][code]["rate"], info


def convert(amount: float, frm: str, to: str, d: date) -> dict:
    r_from, info = rate(frm, d)
    r_to, _ = rate(to, d)
    return {"amount": amount, "from": frm.upper(), "to": to.upper(),
            "result": round(amount * r_from / r_to, 2), "rate": round(r_from / r_to, 6),
            "date": info["date"], "source": info["source"], "stale": info["stale"]}
