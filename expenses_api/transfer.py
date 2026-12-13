"""Експорт операцій у CSV і імпорт з CSV (власний формат або виписка банку).

Експорт: роздільник «;» і BOM — так файл одразу правильно відкривається в
Excel з українською локаллю (і в Google Sheets / Numbers).

Імпорт розпізнає колонки за назвами в заголовку, тож підходить і власний
експорт, і виписки банків (Monobank, ПриватБанк тощо):
  дата      — «дата», «date»
  сума      — перша колонка з «сума», «amount», «sum»
  валюта    — «валюта», «currency» (якщо сума не «в валюті картки»)
  опис      — «опис», «деталі», «призначення», «коментар», «description», «details»
  категорія — «категорія», «category»
  тип       — «тип», «kind» (витрата/дохід, expense/income)
Без колонки «тип»: від'ємні суми — витрати, додатні — доходи (як у виписках);
якщо від'ємних немає взагалі — усе вважається витратами.
Рядки, які вже є (та сама дата, сума, валюта, тип і опис), пропускаються.
"""
import csv
import io
import random
from datetime import date, datetime

from . import crypto, db
from .categories import owner
from .expenses import FIELDS, latest_date, plain, prepare, with_uah
from .server import ApiError, router

HEAD = ["Дата", "Тип", "Сума", "Валюта", "Категорія", "Опис", "Сума в гривнях"]
KIND_UA = {"expense": "Витрата", "income": "Дохід"}


@router.add("GET", "/v1/export.csv", summary="Усі операції у CSV (для Excel / Google Sheets)")
def export_csv(req):
    prepare(owner(req))
    rs = db.conn().execute(f"SELECT {FIELDS} FROM expenses e LEFT JOIN categories c ON c.id=e.category_id "
                           "WHERE e.owner=? ORDER BY e.spent_on, e.id", (owner(req),)).fetchall()
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(HEAD)
    for r in map(plain, rs):
        w.writerow([r["spent_on"], KIND_UA[r["kind"]], f'{r["amount"]:.2f}'.replace(".", ","), r["currency"],
                    r["category"] or "", r["description"],
                    "" if r["amount_uah"] is None else f'{r["amount_uah"]:.2f}'.replace(".", ",")])
    name = f"expenses-{date.today().isoformat()}.csv"
    return 200, "﻿" + out.getvalue(), {"Content-Type": "text/csv; charset=utf-8",
                                            "Content-Disposition": f'attachment; filename="{name}"'}


def find(header, *words, exclude=()):
    for i, h in enumerate(header):
        h = h.strip().lower()
        if any(w in h for w in words) and not any(x in h for x in exclude):
            return i
    return None


def parse_date(s):
    s = s.strip()
    for fmt, n in (("%Y-%m-%d", 10), ("%d.%m.%Y", 10), ("%d/%m/%Y", 10), ("%d.%m.%y", 8)):
        try:
            return datetime.strptime(s[:n], fmt).date()
        except ValueError:
            pass
    raise ValueError(f"дата «{s}» не розпізнана")


def parse_amount(s):
    s = s.strip().replace(" ", "").replace(" ", "")
    if "," in s and "." in s:          # 1.234,56 або 1,234.56
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    return float(s)


@router.add("POST", "/v1/import",
            summary="Імпорт операцій з CSV {csv: \"текст файлу\"} (власний експорт або виписка банку)")
def import_csv(req):
    uid = owner(req)
    text = str(req.json().get("csv", "")).lstrip("﻿")
    if not text.strip():
        raise ApiError(400, "csv: file is empty")
    first = text.splitlines()[0]
    delim = max(";,\t", key=first.count)
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(x.strip() for x in r)]
    header, rows = rows[0], rows[1:]
    i_date = find(header, "дата", "date")
    i_amount = find(header, "сума", "amount", "sum", exclude=("гривн", "кешбек", "cashback", "комісі", "залишок", "balance"))
    if i_date is None or i_amount is None:
        raise ApiError(400, "csv: need columns with date and amount (Дата, Сума)")
    i_cur = find(header, "валюта", "currency")
    in_card_uah = "(uah)" in header[i_amount].lower()
    i_desc = find(header, "опис", "деталі", "призначення", "коментар", "description", "details")
    i_cat = find(header, "категорія", "category")
    i_kind = find(header, "тип", "kind", "type")

    c = db.conn()
    cats = {crypto.decrypt(r["name"], "category").casefold(): r["id"]
            for r in c.execute("SELECT id, name FROM categories WHERE owner=?", (uid,))}
    existing = {(r["spent_on"], r["amount"], r["currency"], r["kind"], crypto.decrypt(r["description"], "description"))
                for r in c.execute("SELECT spent_on, amount, currency, kind, description FROM expenses WHERE owner=?",
                                   (uid,))}

    def get(row, i):
        return row[i].strip() if i is not None and i < len(row) else ""

    signed = i_kind is None and any(get(r, i_amount).lstrip().startswith("-") for r in rows)
    imported, skipped, errors = 0, 0, []
    for n, row in enumerate(rows, start=2):
        try:
            d = parse_date(get(row, i_date))
            amount = parse_amount(get(row, i_amount))
            if amount == 0:
                raise ValueError("нульова сума")
            if i_kind is not None:
                k = get(row, i_kind).lower()
                kind = "income" if k.startswith(("дох", "inc", "надх", "+")) else "expense"
            else:
                kind = "income" if signed and amount > 0 else "expense"
            amount = round(abs(amount), 2)
            cur = "UAH" if in_card_uah or i_cur is None else (get(row, i_cur).upper() or "UAH")
            if len(cur) != 3 or not cur.isalpha():
                raise ValueError(f"валюта «{cur}» не розпізнана")
            if d > latest_date():
                raise ValueError("дата в майбутньому")
            desc = get(row, i_desc)[:200]
            if (d.isoformat(), amount, cur, kind, desc) in existing:
                skipped += 1
                continue
            cat_name = get(row, i_cat)[:50]
            cat_id = None
            if cat_name:
                cat_id = cats.get(cat_name.casefold())
                if cat_id is None:
                    with c:
                        cat_id = c.execute("INSERT INTO categories (owner, name, name_idx, color) VALUES (?, ?, ?, ?)",
                                           (uid, crypto.encrypt(cat_name, "category"),
                                            crypto.blind_index(uid, cat_name),
                                            "#%06x" % random.randint(0x202020, 0xdfdfdf))).lastrowid
                    cats[cat_name.casefold()] = cat_id
            data = with_uah({"kind": kind, "amount": amount, "currency": cur, "category_id": cat_id,
                             "description": crypto.encrypt(desc, "description") if desc else "",
                             "spent_on": d.isoformat()}, uid)
            with c:
                c.execute(f"INSERT INTO expenses (owner, {', '.join(data)}) VALUES ({', '.join('?' * (len(data) + 1))})",
                          (uid, *data.values()))
            existing.add((d.isoformat(), amount, cur, kind, desc))
            imported += 1
        except (ValueError, ApiError) as e:
            errors.append({"line": n, "error": getattr(e, "message", None) or str(e)})
    return 200, {"imported": imported, "skipped_duplicates": skipped, "errors": errors[:20],
                 "errors_total": len(errors)}
