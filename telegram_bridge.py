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
        data = urllib.parse.urlencode(params).encode("utf-8")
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
    """Polls for messages and hands each one to answer().

    A chat is never trusted because it spoke first: the first message from an
    unknown chat only raises a question inside the Windows app, and the owner
    has to say "this is me" there. Anything else stays refused and remembered.
    """

    def __init__(self, config, answer, ask_owner) -> None:
        super().__init__(daemon=True)
        self.config = config
        self.answer = answer            # answer(text) -> reply text
        self.ask_owner = ask_owner      # ask_owner(chat_id, label) -> bool
        self.token = (config.get("telegram_token") or "").strip()
        self.chat_id = str(config.get("telegram_chat_id") or "").strip()
        blocked = config.get("telegram_blocked") or []
        self.blocked = set(str(item) for item in blocked if str(item).strip())
        self._stop = threading.Event()
        self._offset = 0

    # ------------------------------------------------------------------ api
    def stop(self) -> None:
        self._stop.set()

    def _bind(self, chat_id) -> None:
        self.chat_id = str(chat_id)
        self.config.set("telegram_chat_id", self.chat_id)
        self.config.save()

    def _block(self, chat_id) -> None:
        self.blocked.add(str(chat_id))
        self.config.set("telegram_blocked", sorted(self.blocked))
        self.config.save()

    # -------------------------------------------------------------- attempts
    def attempts(self) -> list:
        return [item for item in (self.config.get("telegram_pending") or [])
                if isinstance(item, dict)]

    def _note_attempt(self, chat: str, label: str) -> None:
        """Remember every chat that ever knocked, so the list is never empty."""
        import datetime
        items = self.attempts()
        status = ("approved" if str(chat) == str(self.chat_id)
                  else "blocked" if str(chat) in self.blocked else "pending")
        for item in items:
            if str(item.get("chat_id")) == str(chat):
                item.update({"label": label or item.get("label", ""),
                             "status": status,
                             "at": datetime.datetime.now().isoformat(timespec="seconds")})
                break
        else:
            items.append({"chat_id": str(chat), "label": label or "",
                          "status": status,
                          "at": datetime.datetime.now().isoformat(timespec="seconds")})
        self.config.set("telegram_pending", items[-40:])
        self.config.save()
        log(f"telegram attempt: chat={chat} label={label!r} status={status}")

    def approve(self, chat: str) -> None:
        """The owner said yes from the window: bind it, even if it was refused."""
        self.blocked.discard(str(chat))
        self.config.set("telegram_blocked", sorted(self.blocked))
        self._bind(chat)
        self._note_attempt(chat, "")
        send(self.token, chat, "تمام، ربطت الشات ده بجارفيس. ابعت سؤالك.")

    def reject(self, chat: str) -> None:
        """An explicit no: only this blocks a chat."""
        self._block(chat)
        self._note_attempt(chat, "")
        send(self.token, chat, "الشات ده مرفوض من صاحب اللابتوب.")

    def _handle(self, chat: str, text: str, label: str = "") -> None:
        """One incoming message: pair, refuse, or answer. Never auto-trusts."""
        self._note_attempt(chat, label)
        if not self.chat_id:
            if chat in self.blocked:
                send(self.token, chat, "الشات ده مرفوض. صاحبه يقدر يوافق عليه من "
                                       "إعدادات جارفيس على اللابتوب.")
                return
            approved = False
            try:
                approved = bool(self.ask_owner(chat, label))
            except Exception as exc:
                log(f"telegram approval failed: {exc}")
            if approved:
                self.approve(chat)
            else:
                # Ignoring the question is not a refusal: the chat stays pending
                # and can be approved later from the settings list.
                send(self.token, chat, "وصلت رسالتك، بس محتاجة موافقة عمر على "
                                       "اللابتوب الأول. لو مظهرش عنده، يقدر يوافق "
                                       "عليك من الإعدادات ← تيليجرام.")
            return
        if chat != self.chat_id:
            send(self.token, chat, "الشات ده مش مربوط بجارفيس. صاحبه يقدر يوافق عليه "
                                   "من إعدادات جارفيس على اللابتوب.")
            return
        if text in ("/start", "/help"):
            send(self.token, chat, "أنا جارفيس على اللابتوب. ابعت سؤالك.")
            return
        try:
            reply = self.answer(text)
        except Exception as exc:
            reply = f"حصلت مشكلة: {exc}"
        if reply and len(reply) > 3500:
            reply = reply[:3500] + "…"
        send(self.token, chat, reply or "(مفيش رد)")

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
                name = " ".join(str((message.get("from") or {}).get(key) or "")
                                for key in ("first_name", "last_name")).strip()
                label = f"{name} (@{(message.get('from') or {}).get('username') or '—'})"
                self._handle(str(chat), text, label)
                continue
