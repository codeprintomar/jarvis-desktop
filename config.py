"""Settings and small local state for Jarvis Desktop.

The owner's data - settings, memory, log - lives in %APPDATA%\\Jarvis, outside
the install folder, so installing a new version over the old one can never touch
it. An older build kept the same files next to the exe; the first run of this
one copies them across once.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_NAME = "Jarvis"
VERSION = "1.7.0"

DEFAULTS = {
    "gemini_key": "",
    "groq_key": "",
    "ptt_enabled": True,
    "hotkey_talk": "Ctrl+Alt",
    "provider": "auto",                       # auto | gemini | groq
    "gemini_model": "gemini-3.5-flash-lite",
    "groq_text_model": "openai/gpt-oss-120b",
    "groq_fast_model": "qwen/qwen3.8-27b",
    "groq_vision_model": "",
    "stt_model": "whisper-large-v3-turbo",
    "todoery_key": "",
    "todoery_base": "",
    "bridge_enabled": True,                    # laptop <-> server: status, phone commands, one chat
    "bridge_url": "https://jarvis.jarvis-c6dff1.workers.dev",
    "bridge_key": "",                          # empty = jarvis_desk_key.txt next to the program
    "bridge_jobs": False,                      # project jobs stay on Cloud Shell
    "calendar_ics": "",
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_blocked": [],
    "telegram_pending": [],
    "telegram_enabled": True,
    "eleven_key": "",
    "eleven_voice_id": "JBFqnCBsd6RMkjVDRZzb",
    "eleven_model": "eleven_turbo_v2_5",
    "eleven_chars_used": 0,
    "eleven_month": "",
    "gmail_address": "",
    "gmail_app_password": "",
    "briefing_on_start": True,
    "reminders_enabled": True,
    "last_briefing": "",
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


def data_dir() -> Path:
    """Where the owner's own files live: never inside the install folder."""
    override = (os.environ.get("JARVIS_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    appdata = (os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or "").strip()
    if appdata:
        return Path(appdata) / "Jarvis"
    return Path.home() / ".jarvis"


def config_path() -> Path:
    return data_dir() / "jarvis_config.json"


def memory_path() -> Path:
    return data_dir() / "jarvis_memory.json"


def log_path() -> Path:
    return data_dir() / "jarvis.log"


LEGACY_FILES = ("jarvis_config.json", "jarvis_memory.json", "jarvis.log")


def migrate_legacy() -> list[str]:
    """Copy settings and memory from the old install folder into %APPDATA%.

    Runs once per start and only when the new copy does not exist yet, so a key
    the owner pasted into an older build survives this move. The old files are
    left where they are; nothing is deleted.
    """
    target = data_dir()
    source = base_dir()
    if target == source:
        return []
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    moved = []
    for name in LEGACY_FILES:
        old = source / name
        new = target / name
        if not old.is_file() or new.exists():
            continue
        try:
            shutil.copy2(old, new)
            moved.append(name)
        except OSError:
            continue
    if moved:
        log(f"moved {', '.join(moved)} from {source} into {target}")
    return moved


def _read_json(path: Path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return fallback


def _ensure_data_dir() -> None:
    try:
        data_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def _write_json(path: Path, data) -> bool:
    """Write atomically, always as UTF-8, and never raise into the window.

    Arabic text, commas, emoji - all of it is written as UTF-8 explicitly, so
    the Windows console code page (cp1256, cp437) never gets a say.
    """
    tmp = None
    _ensure_data_dir()
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".jarvis-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        return True
    except Exception as exc:                    # noqa: BLE001 - saving must not crash
        try:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        log(f"config write failed: {type(exc).__name__}: {exc}")
        return False


class Config:
    def __init__(self) -> None:
        self.data = dict(DEFAULTS)
        try:
            migrate_legacy()
        except Exception:                       # never stop the program for this
            pass
        self.load()
        self._seed_telegram_attempts()

    def _seed_telegram_attempts(self) -> None:
        """Older builds blocked a first-time chat outright.

        Those chats have to show up in the settings list so the owner can approve
        his own chat without waiting for it to write again.
        """
        try:
            items = [item for item in (self.data.get("telegram_pending") or [])
                     if isinstance(item, dict)]
            known = {str(item.get("chat_id")) for item in items}
            changed = False
            for chat in (self.data.get("telegram_blocked") or []):
                if str(chat) in known:
                    continue
                items.append({"chat_id": str(chat), "label": "",
                              "status": "blocked", "at": ""})
                changed = True
            if changed:
                self.data["telegram_pending"] = items[-40:]
                self.save()
        except Exception:
            pass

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

    def save(self) -> bool:
        return _write_json(config_path(), self.data)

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


def save_memory(data: dict) -> bool:
    return _write_json(memory_path(), data)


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


def add_activity(kind: str, text: str) -> None:
    """What just happened, so the next command knows the context."""
    try:
        data = load_memory()
        items = data.get("activity") or []
        items.append({"at": _now(), "kind": kind, "text": (text or "")[:200]})
        data["activity"] = items[-15:]
        save_memory(data)
    except Exception:
        pass


def recent_activity(limit: int = 5) -> list:
    try:
        data = load_memory()
        return [item for item in (data.get("activity") or [])
                if isinstance(item, dict)][-limit:]
    except Exception:
        return []


def save_turns(turns: list) -> None:
    """Keep the last exchanges across restarts, so he can say "and that file?"."""
    try:
        data = load_memory()
        data["recent_turns"] = [{"role": t.get("role", "user"),
                                 "text": (t.get("text") or "")[:600]}
                                for t in (turns or [])][-8:]
        save_memory(data)
    except Exception:
        pass


def load_turns() -> list:
    try:
        data = load_memory()
        return [turn for turn in (data.get("recent_turns") or [])
                if isinstance(turn, dict) and (turn.get("text") or "").strip()]
    except Exception:
        return []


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
        _ensure_data_dir()
        with open(log_path(), "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{_now()}  {message}\n")
    except Exception:                           # noqa: BLE001 - logging must not crash
        pass


def utf8_stdio() -> None:
    """Make text UTF-8 everywhere before anything can touch Arabic.

    Two things bite on a Windows machine set to an Arabic code page: the console
    streams, and every library that calls open()/str.encode() without naming an
    encoding, which falls back to the *locale* codec (cp1256). Both are fixed
    here, at startup, for our code and for every library that comes after.
    """
    import locale
    try:
        locale.getpreferredencoding = lambda *args, **kwargs: "utf-8"
    except Exception:
        pass
    try:
        locale.getencoding = lambda *args, **kwargs: "utf-8"
    except Exception:
        pass
    try:
        import io
        io.text_encoding = lambda encoding=None, stacklevel=2: encoding or "utf-8"
    except Exception:
        pass

    # A frozen windowed program has no stdout at all, and a console one is on
    # the Windows code page. Either way, text must never hit the locale codec.
    class _Silent:
        encoding = "utf-8"
        errors = "replace"

        def write(self, *_args, **_kwargs):
            return 0

        def flush(self):
            return None

        def isatty(self):
            return False

    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            setattr(sys, name, _Silent())
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            setattr(sys, name, _Silent())
