"""Налаштування сервісу. Усе можна перевизначити змінними оточення."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HOST = os.environ.get("EXP_HOST", "127.0.0.1")
PORT = int(os.environ.get("EXP_PORT", "8001"))
DB_PATH = os.environ.get("EXP_DB", str(ROOT / "expenses.db"))
LOG_PATH = os.environ.get("EXP_LOG", str(ROOT / "requests.log"))

# Звідки дозволено звертатися з браузера (CORS)
ALLOWED_ORIGINS = [o for o in os.environ.get(
    "EXP_ORIGINS", "https://yan-chornomord.politechlinux.webuniverseua.com"
).split(",") if o]

# Зовнішнє джерело: офіційні курси НБУ (публічне API без ключа)
NBU_URL = os.environ.get("EXP_NBU_URL", "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange")
NBU_TIMEOUT = float(os.environ.get("EXP_NBU_TIMEOUT", "5"))
