"""Reading the owner's mail, read-only, over IMAP.

Gmail app password + IMAP needs the least from him: no Cloud project, no
consent screen, one password pasted once. The mailbox is opened with EXAMINE,
which is read-only at the protocol level, and this module has no code that
sends, deletes, moves or marks anything.
"""
from __future__ import annotations

import email
import imaplib
import re
from email.header import decode_header, make_header

HOST = "imap.gmail.com"
PORT = 993
TIMEOUT = 25


class MailError(Exception):
    pass


def _connect(config):
    address = (config.get("gmail_address") or "").strip()
    password = (config.get("gmail_app_password") or "").strip()
    if not address or not password:
        raise MailError("الإيميل مش مظبوط. افتح الإعدادات وحط عنوان الجيميل و«كلمة مرور التطبيق».")
    try:
        client = imaplib.IMAP4_SSL(HOST, PORT, timeout=TIMEOUT)
    except (OSError, imaplib.IMAP4.error) as exc:
        raise MailError(f"مش قادر أوصل لجيميل: {exc}")
    try:
        client.login(address, password)
    except imaplib.IMAP4.error:
        raise MailError("جوجل رفض الباسورد. لازم «كلمة مرور تطبيق» من إعدادات حساب جوجل، "
                        "مش باسورد الحساب.")
    client.select("INBOX", readonly=True)          # read-only, always
    return client


def _decode(value) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return str(value)


def _body_text(message, limit: int = 3000) -> str:
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(
                    part.get("Content-Disposition") or ""):
                payload = part.get_payload(decode=True) or b""
                return payload.decode(part.get_content_charset() or "utf-8", "replace")[:limit]
        for part in message.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                return strip_html(payload.decode(part.get_content_charset() or "utf-8",
                                                 "replace"))[:limit]
        return ""
    payload = message.get_payload(decode=True) or b""
    text = payload.decode(message.get_content_charset() or "utf-8", "replace")
    if message.get_content_type() == "text/html":
        text = strip_html(text)
    return text[:limit]


def strip_html(raw: str) -> str:
    import html
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", text)).strip()


def _summarise(client, ids: list, limit: int) -> list:
    out = []
    for ident in ids[:limit]:
        status, data = client.fetch(ident, "(RFC822)")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            continue
        message = email.message_from_bytes(data[0][1])
        out.append({
            "id": ident.decode("ascii", "replace") if isinstance(ident, bytes) else str(ident),
            "subject": _decode(message.get("Subject")) or "(بدون عنوان)",
            "from": _decode(message.get("From")),
            "date": _decode(message.get("Date")),
            "snippet": " ".join(_body_text(message, 300).split())[:200],
        })
    return out


def _search_ids(client, criterion: str) -> list:
    status, data = client.search(None, criterion)
    if status != "OK":
        raise MailError("بحث جوجل رفض الطلب.")
    ids = (data[0] or b"").split()
    return list(reversed(ids))                     # newest first


def inbox(config, limit: int = 8) -> list:
    client = _connect(config)
    try:
        return _summarise(client, _search_ids(client, "ALL"), limit)
    finally:
        try:
            client.logout()
        except Exception:
            pass


def unseen(config, limit: int = 8) -> list:
    client = _connect(config)
    try:
        return _summarise(client, _search_ids(client, "UNSEEN"), limit)
    finally:
        try:
            client.logout()
        except Exception:
            pass


def search(config, query: str, limit: int = 8) -> list:
    client = _connect(config)
    try:
        text = (query or "").strip()
        if not text:
            return []
        if re.search(r"[\u0600-\u06FF]", text):
            criterion = f'SUBJECT "{text}"'
        else:
            criterion = f'(OR SUBJECT "{text}" FROM "{text}")'
        return _summarise(client, _search_ids(client, criterion), limit)
    finally:
        try:
            client.logout()
        except Exception:
            pass


def read_message(config, ident: str, limit: int = 3000) -> dict:
    client = _connect(config)
    try:
        status, data = client.fetch(str(ident).encode("ascii", "replace"), "(RFC822)")
        if status != "OK" or not data or not isinstance(data[0], tuple):
            raise MailError("مش لاقي الرسالة دي.")
        message = email.message_from_bytes(data[0][1])
        return {
            "subject": _decode(message.get("Subject")) or "(بدون عنوان)",
            "from": _decode(message.get("From")),
            "to": _decode(message.get("To")),
            "date": _decode(message.get("Date")),
            "body": _body_text(message, limit),
        }
    finally:
        try:
            client.logout()
        except Exception:
            pass


def format_list(items: list, heading: str) -> str:
    if not items:
        return heading + "\nمفيش رسايل."
    lines = [heading]
    for index, item in enumerate(items, 1):
        lines.append(f"{index}. {item['subject']}\n   من: {item['from']} • {item['date']}")
        if item.get("snippet"):
            lines.append("   " + item["snippet"][:160])
    return "\n".join(lines)
