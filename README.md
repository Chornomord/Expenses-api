# Expenses API

Курсова робота з дисципліни «Мережеві інформаційні технології» — **Чорноморд Ян, КІСК-11**.

Сервіс обліку витрат у різних валютах. Кожна витрата автоматично
перераховується в гривні за **офіційним курсом НБУ на дату витрати**;
статистику можна дивитися в будь-якій валюті.

| | Адреса |
|---|---|
| API | https://api.yan-chornomord.politechlinux.webuniverseua.com |
| Сайт | https://yan-chornomord.politechlinux.webuniverseua.com/expenses/ |
| API (власний домен) | https://api.expenses.chornomord.com |
| Сайт (власний домен) | https://expenses.chornomord.com |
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

Усі основні ендпоінти вимагають **або** заголовок `X-API-Key`, **або** `Authorization: Bearer <токен сесії>`.
Без них або з невірними даними — `401`. Ключі видає адміністратор:

```bash
python3 manage.py create-key "Ім'я" --limit 60   # ключ показується один раз
python3 manage.py list-keys
python3 manage.py revoke-key 3
```

### Логін і пароль

Власник ключа один раз задає логін і пароль (`PUT /v1/auth/credentials` з `X-API-Key`),
далі входить без ключа: `POST /v1/auth/login {username, password}` → токен сесії на 30 днів.

- Логін — від 1 символу (без пробілів, регістр не важливий), пароль — від 4 символів.
- Паролі: PBKDF2-HMAC-SHA256, 600 000 ітерацій, випадкова сіль.
- Неіснуючий логін і неправильний пароль дають **однакову** відповідь
  `401 {"error": "invalid username or password"}` за однаковий час (для неіснуючого логіну
  рахується фіктивний хеш) — не можна дізнатися, чи існує акаунт.
- Не більше 10 спроб входу за хвилину з однієї IP (`429`).
- Нові логін/пароль скасовують усі попередні сесії ключа. `POST /v1/auth/logout` — вихід.

У базі зберігається **лише SHA-256-хеш** ключа (і токенів сесій). Дані (категорії, витрати) прив'язані до ключа:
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

### Вхід (публічний)

| Метод | Шлях | Опис |
|---|---|---|
| POST | `/v1/auth/login` | Логін і пароль → токен сесії |
| POST | `/v1/auth/register` | Реєстрація `{username, password, name?}` → новий окремий акаунт і сесія (3 на хв з IP) |

### Основні (потрібен `X-API-Key` або сесія) — 23 ендпоінти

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
| GET | `/v1/stats/summary` | Підсумок по категоріях (з кольорами) `?month=YYYY-MM` або `?from=&to=`, `&currency=` |
| GET | `/v1/stats/monthly` | Витрати по місяцях |
| GET | `/v1/stats/top` | Найбільші витрати за сумою в гривнях `?limit=5&from=&to=` |
| GET | `/v1/conversions` | Збережені конвертації |
| POST | `/v1/conversions` | Конвертувати за курсом НБУ і зберегти `{amount, from, to, date?}` |
| DELETE | `/v1/conversions/{id}` | Видалити збережену конвертацію |
| PUT | `/v1/auth/credentials` | Задати/змінити логін і пароль `{username, password}` |
| POST | `/v1/auth/logout` | Завершити сесію |
| GET | `/v1/me` | Поточний ключ, ліміт, кількість запитів |
| PUT | `/v1/me` | Змінити ім'я, яке показує сайт `{name}` (1–60 символів) |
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

## Сторінка для кожного логіна

Новий користувач реєструється прямо на сайті («Зареєструватися»): для нього створюється окремий
акаунт (свій ключ, дані й ім'я), API ключ вручну видавати не потрібно.

Кожен користувач має власну адресу: `https://expenses.chornomord.com/u/<логін>`
(на дзеркалі politechlinux — `/expenses/?u=<логін>`). Після входу сайт сам переходить
на сторінку свого логіна. Відкрита сторінка іншого логіна показує форму входу з уже
вписаним логіном, тож чужі дані без пароля не видно. Nginx віддає для `/u/*` той самий
`index.html` (`deploy/nginx-chornomord.conf`).

## Шифрування даних

Назви категорій, описи витрат і логіни зберігаються в базі зашифрованими **AES-256-GCM**
(`expenses_api/crypto.py`). Ключ — окремий файл `/etc/expenses-api/secret.key` (600, власник
`expenses`), не в базі й не в git. Для пошуку логіну і перевірки унікальності назв використовується
«сліпий індекс» — HMAC-SHA256 від значення. Суми, валюти й дати не шифруються: по них SQL рахує
статистику. Паролі, ключі API й токени сесій взагалі не зберігаються — лише їхні хеші.
Стара база мігрується автоматично при старті (шифрування + `VACUUM`).

**Без ключа шифрування дані не відновити** — тримайте його копію окремо від бекапів бази.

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
python3 -m unittest -v                     # 16 інтеграційних тестів з моком НБУ
```

## Розгортання

Власний домен (Cloudflare, A-записи `expenses` і `api.expenses` → 136.114.43.127, **DNS only**):
`deploy/setup-chornomord.sh` перевіряє DNS, отримує сертифікат і вмикає `deploy/nginx-chornomord.conf`.

`deploy/deploy.sh` — клонує/оновлює репозиторій у `/opt/expenses-api`, проганяє тести,
встановлює `deploy/expenses-api.service` і `deploy/nginx-api.conf`, копіює `web/` у
`/var/www/html/expenses/`.
