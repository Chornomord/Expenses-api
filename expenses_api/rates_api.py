"""Ендпоінти курсів валют (зовнішнє джерело — НБУ)."""
from datetime import date

from . import nbu
from .expenses import parse_date
from .server import ApiError, router


def query_date(req):
    return date.fromisoformat(parse_date(req.query["date"], "date")) if "date" in req.query else date.today()


@router.add("GET", "/v1/rates", summary="Усі курси НБУ на дату ?date=YYYY-MM-DD (за замовчуванням сьогодні)")
def all_rates(req):
    return 200, nbu.rates_for(query_date(req))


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
