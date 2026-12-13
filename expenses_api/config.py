"""Налаштування сервісу. Усе можна перевизначити змінними оточення."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HOST = os.environ.get("EXP_HOST", "127.0.0.1")
PORT = int(os.environ.get("EXP_PORT", "8001"))
DB_PATH = os.environ.get("EXP_DB", str(ROOT / "expenses.db"))
LOG_PATH = os.environ.get("EXP_LOG", str(ROOT / "requests.log"))
# Ключ шифрування даних (окремо від бази!)
KEY_FILE = os.environ.get("EXP_KEY_FILE", str(ROOT / "secret.key"))

# Звідки дозволено звертатися з браузера (CORS)
ALLOWED_ORIGINS = [o for o in os.environ.get(
    "EXP_ORIGINS", "https://yan-chornomord.politechlinux.webuniverseua.com,https://expenses.chornomord.com"
).split(",") if o]

# Зовнішнє джерело: офіційні курси НБУ (публічне API без ключа)
NBU_URL = os.environ.get("EXP_NBU_URL", "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange")
NBU_HIST_URL = os.environ.get("EXP_NBU_HIST_URL", "https://bank.gov.ua/NBU_Exchange/exchange_site")
NBU_TIMEOUT = float(os.environ.get("EXP_NBU_TIMEOUT", "5"))

# Паролі: PBKDF2-HMAC-SHA256 (рекомендація OWASP — 600 000 ітерацій)
PBKDF2_ITER = int(os.environ.get("EXP_PBKDF2_ITER", "600000"))
SESSION_DAYS = int(os.environ.get("EXP_SESSION_DAYS", "30"))
LOGIN_ATTEMPTS_PER_MIN = int(os.environ.get("EXP_LOGIN_LIMIT", "10"))
ACCOUNT_RATE_LIMIT = int(os.environ.get("EXP_ACCOUNT_LIMIT", "300"))   # запитів/хв для акаунтів, створених реєстрацією (сайт робить кілька запитів на дію)
REGISTER_PER_MIN = int(os.environ.get("EXP_REGISTER_LIMIT", "3"))   # реєстрацій з однієї IP за хвилину
IMPORT_MAX_BYTES = 2_000_000   # найбільший CSV для імпорту
