# Expenses API

Курсова робота з дисципліни «Мережеві інформаційні технології» — **Чорноморд Ян, КІСК-11**.

Сервіс обліку витрат у різних валютах. Кожна витрата автоматично
перераховується в гривні за **офіційним курсом НБУ на дату витрати**;
статистику можна дивитися в будь-якій валюті.

| | Адреса |
|---|---|
| API | https://api.yan-chornomord.politechlinux.webuniverseua.com |
| Сайт | https://yan-chornomord.politechlinux.webuniverseua.com/expenses/ |
| Карта ендпоінтів | https://api.yan-chornomord.politechlinux.webuniverseua.com/endpoints |
| OpenAPI | https://api.yan-chornomord.politechlinux.webuniverseua.com/openapi.json |

## Архітектура

```
Браузер / curl ──HTTPS──▶ Nginx (443, сертифікат Let's Encrypt)
                              │ proxy_pass http://127.0.0.1:8001
                              ▼
                     Python-застосунок (systemd: expenses-api)
                       ├─ SQLite /var/lib/expenses-api/expenses.db
                       ├─ лог  /var/log/expenses-api/requests.log
                       └─ HTTPS ──▶ bank.gov.ua (курси НБУ, з кешем)
```

- Лише стандартна бібліотека Python 3 (`http.server`, `sqlite3`, `urllib`) — без залежностей.
- Застосунок слухає тільки `127.0.0.1`, ззовні доступний лише через Nginx і лише по HTTPS
  (HTTP → 301 на HTTPS).

## Автентифікація

Усі основні ендпоінти вимагають заголовок `X-API-Key`. Без ключа або з невірним/відкликаним
ключем — `401`. Ключі видає адміністратор:

```bash
python3 manage.py create-key "Ім'я" --limit 60   # ключ показується один раз
python3 manage.py list-keys
python3 manage.py revoke-key 3
```

У базі зберігається **лише SHA-256-хеш** ключа. Дані (категорії, витрати) прив'язані до ключа:
кожен ключ бачить тільки своє.

**Rate limit:** не більше N запитів за 60 секунд для кожного ключа (N задається при створенні,
типово 60). Понад ліміт — `429` і заголовок `Retry-After`. У кожній відповіді є
`X-RateLimit-Limit` і `X-RateLimit-Remaining`.

**Логування:** кожен запит записується (час, IP, ключ, метод, шлях, статус, тривалість) у
таблицю `request_log` і файл `requests.log`. Свої запити можна переглянути через `GET /v1/logs`.

## Ендпоінти

### Службові (публічні, без ключа)

| Метод | Шлях | Опис |
|---|---|---|
| GET | `/health` | Чи працює сервіс, аптайм |
| GET | `/version` | Версія застосунку (`VERSION`) і git-коміт (визначається автоматично) |
| GET | `/endpoints` | Карта всіх ендпоінтів (генерується з коду) |
| GET | `/openapi.json` | Специфікація OpenAPI 3.0 |

### Основні (потрібен `X-API-Key`) — 17 ендпоінтів

| Метод | Шлях | Опис |
|---|---|---|
| GET | `/v1/categories` | Список категорій |
| POST | `/v1/categories` | Створити категорію `{name, color?}` |
| PUT | `/v1/categories/{id}` | Змінити категорію |
| DELETE | `/v1/categories/{id}` | Видалити категорію (витрати лишаються без категорії) |
| GET | `/v1/expenses` | Список витрат; `?from=&to=&category_id=&currency=&limit=&offset=` |
| GET | `/v1/expenses/{id}` | Одна витрата |
| POST | `/v1/expenses` | Додати `{amount, currency?, category_id?, description?, spent_on?}` |
| PUT | `/v1/expenses/{id}` | Змінити будь-які поля (курс перераховується) |
| DELETE | `/v1/expenses/{id}` | Видалити |
| GET | `/v1/rates` | Курси НБУ на дату `?date=YYYY-MM-DD` |
| GET | `/v1/rates/{code}` | Курс однієї валюти |
| GET | `/v1/convert` | `?amount=100&from=USD&to=EUR&date=` |
| GET | `/v1/stats/summary` | Підсумок за період по категоріях `?from=&to=&currency=` |
| GET | `/v1/stats/monthly` | Витрати по місяцях |
| GET | `/v1/stats/top` | Найбільші витрати за сумою в гривнях `?limit=5&from=&to=` |
| GET | `/v1/me` | Поточний ключ, ліміт, кількість запитів |
| GET | `/v1/logs` | Останні запити поточного ключа |

### Приклади

```bash
API=https://api.yan-chornomord.politechlinux.webuniverseua.com
K="X-API-Key: exp_..."

curl $API/version
curl -H "$K" -X POST -H 'Content-Type: application/json' \
     -d '{"amount": 12.5, "currency": "USD", "description": "Обід"}' $API/v1/expenses
curl -H "$K" "$API/v1/stats/summary?currency=EUR"
curl -i $API/v1/expenses            # 401
```

### Коди відповідей

`200` OK · `201` створено · `204` видалено · `400` помилка валідації · `401` немає/невірний ключ ·
`404` не знайдено · `405` метод не підтримується · `409` дублікат · `429` перевищено ліміт ·
`503` НБУ недоступний і немає кешу.

## Зовнішнє джерело: НБУ

`https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?date=YYYYMMDD&json` — офіційні
курси. Курси кешуються в таблиці `rates` (минулі дати не змінюються — запит до НБУ один раз;
сьогоднішні оновлюються не частіше разу на годину).

**Якщо НБУ недоступний:** віддаються останні курси з кешу з `"stale": true`; якщо кешу немає —
`503`. Витрата в іноземній валюті все одно зберігається (з `amount_uah: null`) і дораховується
при наступному запиті статистики.

## Локальний запуск і тести

```bash
python3 manage.py create-key "dev"
python3 -m expenses_api                    # http://127.0.0.1:8001
python3 -m unittest -v                     # 10 інтеграційних тестів з моком НБУ
```

## Розгортання

`deploy/deploy.sh` — клонує/оновлює репозиторій у `/opt/expenses-api`, проганяє тести,
встановлює `deploy/expenses-api.service` і `deploy/nginx-api.conf`, копіює `web/` у
`/var/www/html/expenses/`.
