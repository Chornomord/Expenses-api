"""Шифрування даних у базі (AES-256-GCM).

Шифруються текстові дані користувача: назви категорій, описи витрат і
логіни. У базі вони лежать як "enc:v1:<base64(nonce|шифротекст|тег)>",
тож з украденого файлу бази їх не прочитати без ключа.

Ключ (32 випадкові байти) зберігається ОКРЕМО від бази — у файлі
EXP_KEY_FILE (на сервері /etc/expenses-api/secret.key, права 600).
З нього через HMAC виводяться два підключі:
  * enc — для AES-GCM;
  * idx — для «сліпого індексу» HMAC-SHA256: детермінований відбиток,
    за яким можна шукати логін і перевіряти унікальність назви
    категорії, не розшифровуючи всю таблицю.

Суми, валюти й дати не шифруються: по них SQL рахує статистику
(SUM, GROUP BY, фільтри за датою).
"""
import base64
import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import config

PREFIX = "enc:v1:"
_keys = None


def _load():
    global _keys
    if _keys is None:
        path = config.KEY_FILE
        if not os.path.exists(path):
            # локальна розробка/тести: створити ключ автоматично
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(secrets.token_bytes(32))
        with open(path, "rb") as f:
            master = f.read()
        if len(master) != 32:
            raise RuntimeError(f"{path}: expected 32 bytes")
        _keys = (hmac.new(master, b"enc", hashlib.sha256).digest(),
                 hmac.new(master, b"idx", hashlib.sha256).digest())
    return _keys


def encrypt(text, field: str):
    """field (назва колонки) додається як AAD: шифротекст не можна
    непомітно перенести в іншу колонку."""
    if text is None:
        return None
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_load()[0]).encrypt(nonce, str(text).encode(), field.encode())
    return PREFIX + base64.b64encode(nonce + ct).decode()


def decrypt(value, field: str):
    if not isinstance(value, str) or not value.startswith(PREFIX):
        return value          # None або старе незашифроване значення
    raw = base64.b64decode(value[len(PREFIX):])
    return AESGCM(_load()[0]).decrypt(raw[:12], raw[12:], field.encode()).decode()


def blind_index(*parts) -> str:
    """Детермінований HMAC для пошуку: регістр не враховується."""
    msg = "\x1f".join(str(p).casefold() for p in parts).encode()
    return hmac.new(_load()[1], msg, hashlib.sha256).hexdigest()
