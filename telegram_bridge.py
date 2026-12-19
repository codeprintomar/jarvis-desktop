"""Talk to the desktop Jarvis from Telegram.

Long polling (getUpdates) rather than a webhook, so it needs no public address
and does not collide with the office bot's webhook as long as it uses its own
bot token. The first chat that says hello is remembered as the owner's chat, so
nobody else who finds the bot can drive the laptop.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request

from config import log

API = "https://api.telegram.org/bot{token}/{method}"
TIMEOUT = 40


def _call(token: str, method: str, params: dict | None = None, timeout: int = TIMEOUT):
    url = API.format(token=token, method=method)
    data = None
    if params:
        data = urllib.parse.urlencode(params).encode()
    request = urllib.request.Request(url, data=data, method="POST" if data else "GET",
                                     headers={"User-Agent": "jarvis-desktop/1.2"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def send(token: str, chat_id, text: str) -> bool:
    try:
        _call(token, "sendMessage", {"chat_id": str(chat_id), "text": text[:3900]})
        return True
    except Exception as exc:
        log(f"telegram send failed: {exc}")
        return False


class TelegramBridge(threading.Thread):
    """Polls for messages and hands each one to answer()."""

    def __init__(self, config, answer, on_bind=None) -> None:
        super().__init__(daemon=True)
        self.config = config
        self.answer = answer            # answer(text) -> reply text
        self.on_bind = on_bind or (lambda chat_id: None)
        self.token = (config.get("telegram_token") or "").strip()
        self.chat_id = str(config.get("telegram_chat_id") or "").strip()
        self._stop = threading.Event()
        self._offset = 0

    # ------------------------------------------------------------------ api
    def stop(self) -> None:
        self._stop.set()

    def _bind(self, chat_id) -> None:
        self.chat_id = str(chat_id)
        self.config.set("telegram_chat_id", self.chat_id)
        self.config.save()
        self.on_bind(self.chat_id)

    def run(self) -> None:
        if not self.token:
            return
        log("telegram bridge started")
        while not self._stop.is_set():
            try:
                data = _call(self.token, "getUpdates",
                             {"offset": self._offset, "timeout": 25}, timeout=35)
            except Exception as exc:
                log(f"telegram poll failed: {exc}")
                time.sleep(5)
                continue
            for update in data.get("result") or []:
                self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
                message = update.get("message") or update.get("edited_message") or {}
                chat = (message.get("chat") or {}).get("id")
                text = (message.get("text") or "").strip()
                if chat is None or not text:
                    continue
                if not self.chat_id:
                    self._bind(chat)
                    send(self.token, chat, "تمام، ربطت الشات ده بجارفيس على اللابتوب. "
                                           "ابعت أي حاجة وأنا أرد.")
                    continue
                if str(chat) != self.chat_id:
                    send(self.token, chat, "الشات ده مش مربوط بجارفيس.")
                    continue
                if text in ("/start", "/help"):
                    send(self.token, chat, "أنا جارفيس على اللابتوب. ابعت سؤالك أو أمرك.")
                    continue
                try:
                    reply = self.answer(text)
                except Exception as exc:
                    reply = f"حصلت مشكلة: {exc}"
                send(self.token, chat, reply or "(مفيش رد)")
