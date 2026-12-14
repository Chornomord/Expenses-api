"""Ендпоінти курсів валют (зовнішнє джерело — НБУ)."""
from datetime import date, timedelta

from . import nbu
from .expenses import parse_date
from .server import ApiError, router


def query_date(req):
    return date.fromisoformat(parse_date(req.query["date"], "date")) if "date" in req.query else date.today()


@router.add("GET", "/v1/rates", summary="Усі курси НБУ на дату ?date=YYYY-MM-DD (за замовчуванням сьогодні)")
def all_rates(req):
    return 200, nbu.rates_for(query_date(req))


@router.add("GET", "/rates/now", public=True,
            summary="Публічно: курси USD/EUR/PLN/GBP на сьогодні і коли їх востаннє взято з НБУ")
def rates_now(req):
    from . import db
    codes = ("USD", "EUR", "PLN", "GBP")
    info = nbu.rates_for(date.today())      # раз на годину оновлюється з НБУ
    fetched = db.conn().execute("SELECT MAX(fetched_at) FROM rates WHERE rate_date=?", (info["date"],)).fetchone()[0]
    # Для порівняння — два попередні робочі дні: на суботу й неділю НБУ лишає п'ятничний курс,
    # тож порівнювати з ними немає сенсу
    days, d = [], date.fromisoformat(info["date"])
    while len(days) < 2:
        d -= timedelta(days=1)
        if d.weekday() >= 5:
            continue
        try:
            r = nbu.rates_for(d)
            days.append({"date": r["date"], "rates": {c: r["rates"][c]["rate"] for c in codes if c in r["rates"]}})
        except ApiError:
            break
    return 200, {"date": info["date"], "stale": info["stale"], "fetched_at": fetched, "refresh_minutes": 60,
                 "rates": {c: info["rates"][c]["rate"] for c in codes if c in info["rates"]}, "previous": days}


@router.add("GET", "/v1/rates/history", summary="Курс валюти за період ?currency=USD&days=30 (до 366)")
def rate_history(req):
    code = req.query.get("currency", "USD").upper()
    if code == "UAH" or not code.isalpha() or len(code) != 3:
        raise ApiError(400, "currency: foreign ISO code like USD")
    try:
        days = int(req.query.get("days", "30"))
    except ValueError:
        raise ApiError(400, "days: integer")
    days = max(7, min(days, 366))
    end = date.today()
    points = nbu.history(code, end - timedelta(days=days - 1), end)
    first, last = points[0]["rate"], points[-1]["rate"]
    return 200, {"currency": code, "days": days, "points": points,
                 "min": min(p["rate"] for p in points), "max": max(p["rate"] for p in points),
                 "change": round(last - first, 4), "change_pct": round((last - first) / first * 100, 2)}


@router.add("GET", "/v1/rates/{code}", summary="Курс однієї валюти до гривні ?date=")
def one_rate(req):
    code = req.params["code"].upper()
    r, info = nbu.rate(code, query_date(req))
    out = {"code": code, "name": info["rates"][code]["name"], "rate": r,
           "date": info["date"], "source": info["source"], "stale": info["stale"]}
    if "requested_date" in info:
        out["requested_date"] = info["requested_date"]
    return 200, out


@router.add("GET", "/v1/convert", summary="Конвертація ?amount=&from=USD&to=EUR&date=")
def convert(req):
    try:
        amount = float(req.query.get("amount", ""))
    except ValueError:
        raise ApiError(400, "amount: number required")
    return 200, nbu.convert(amount, req.query.get("from", "UAH"), req.query.get("to", "UAH"), query_date(req))
