"""Settings and small local state for Jarvis Desktop.

Everything the program remembers lives next to the program itself, in the folder
it was installed into (the owner installs on D:\\Jarvis), so a reinstall or a
move of the folder keeps the settings and the memory with it.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

APP_NAME = "Jarvis"
VERSION = "1.4.0"

DEFAULTS = {
    "gemini_key": "",
    "groq_key": "",
    "provider": "auto",                       # auto | gemini | groq
    "gemini_model": "gemini-3.5-flash-lite",
    "groq_text_model": "openai/gpt-oss-120b",
    "groq_fast_model": "qwen/qwen3.8-27b",
    "groq_vision_model": "",
    "stt_model": "whisper-large-v3-turbo",
    "todoery_key": "",
    "todoery_base": "",
    "calendar_ics": "",
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_blocked": [],
    "telegram_enabled": True,
    "voice_reply": True,
    "voice_input": True,
    "autostart": True,
    "confirm_dangerous": True,
    "first_run_done": False,
    "orb_visible": True,
    "close_to_tray": True,
    "window_x": None,
    "window_y": None,
    "orb_x": None,
    "orb_y": None,
}


def base_dir() -> Path:
    """The folder Jarvis runs from: the install folder for the built program."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def config_path() -> Path:
    return base_dir() / "jarvis_config.json"


def memory_path() -> Path:
    return base_dir() / "jarvis_memory.json"


def log_path() -> Path:
    return base_dir() / "jarvis.log"


def _read_json(path: Path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return fallback


def _write_json(path: Path, data) -> None:
    """Write atomically so a crash never leaves a half-written settings file."""
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".jarvis-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        try:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


class Config:
    def __init__(self) -> None:
        self.data = dict(DEFAULTS)
        self.load()

    def load(self) -> None:
        stored = _read_json(config_path(), {})
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in DEFAULTS:
                    self.data[key] = value
        # Environment variables win only when nothing was saved, so a key the
        # owner set once by hand keeps working without being stored.
        if not self.data.get("gemini_key"):
            self.data["gemini_key"] = (os.environ.get("GEMINI_API_KEY")
                                       or os.environ.get("GOOGLE_API_KEY") or "")
        if not self.data.get("groq_key"):
            self.data["groq_key"] = os.environ.get("GROQ_API_KEY", "")

    def save(self) -> None:
        _write_json(config_path(), self.data)

    def get(self, key, default=None):
        return self.data.get(key, DEFAULTS.get(key, default))

    def set(self, key, value) -> None:
        self.data[key] = value

    def __getitem__(self, key):
        return self.get(key)


# ---------------------------------------------------------------- memory file

def load_memory() -> dict:
    data = _read_json(memory_path(), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("facts", [])
    data.setdefault("chats", [])
    return data


def save_memory(data: dict) -> None:
    _write_json(memory_path(), data)


def add_fact(text: str, source: str = "user") -> str:
    text = (text or "").strip()
    if not text:
        return "ما فيش حاجة أحفظها."
    data = load_memory()
    facts = data["facts"]
    if any(f.get("text") == text for f in facts):
        return "الحاجة دي محفوظة عندي أصلاً."
    facts.append({"text": text, "source": source, "at": _now()})
    data["facts"] = facts[-200:]
    save_memory(data)
    return "تمام، حفظتها."


def search_memory(query: str, limit: int = 8) -> list[str]:
    data = load_memory()
    words = [w for w in (query or "").lower().split() if len(w) > 1]
    scored = []
    for fact in data["facts"]:
        text = fact.get("text", "")
        low = text.lower()
        score = sum(1 for w in words if w in low)
        if score or not words:
            scored.append((score, text))
    scored.sort(key=lambda item: -item[0])
    return [text for _, text in scored[:limit]]


def _now() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def log(message: str) -> None:
    """Append one line to jarvis.log; never raise because of logging."""
    try:
        with open(log_path(), "a", encoding="utf-8") as fh:
            fh.write(f"{_now()}  {message}\n")
    except OSError:
        pass
