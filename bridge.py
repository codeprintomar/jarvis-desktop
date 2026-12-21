"""The bridge to the Jarvis server.

Three things run here, on background threads, so the phone and the laptop see
the same Jarvis:

* **Status** - the laptop tells the server how it is doing (CPU, RAM, disk,
  battery, machine name) every 30 seconds, so the dashboard on the phone shows
  real numbers instead of "the laptop is not connected".
* **Commands** - the phone asks for something on the laptop ("open Chrome",
  "take a screenshot"); the server puts it in a queue and this thread picks it
  up, runs it with the normal tools, and reports what happened. Nothing runs
  twice: an item is claimed before it is executed.
* **Chat** - every line he says on the laptop is uploaded, and every line the
  phone or Telegram said is pulled down, so both sides show one conversation.

Nothing here touches the model or the UI directly: the window hands in two
callbacks (`run_tool` and `on_turn`) and the bridge only moves data.

The password is the same one the phone uses (`jarvis_desk_key.txt` next to the
program, or the `bridge_key` setting). Without it the bridge stays quiet and
the rest of the program works exactly as before.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_SERVER = "https://jarvis.jarvis-c6dff1.workers.dev"
TIMEOUT = 12
STATUS_EVERY = 30.0
DESK_EVERY = 4.0
SYNC_EVERY = 12.0


def _read_key_file() -> str:
    """The password the phone uses, if it is lying next to the program."""
    here = Path(__file__).resolve().parent
    candidates = [here / "jarvis_desk_key.txt"]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "Jarvis" / "jarvis_desk_key.txt")
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            continue
    return ""


def _cpu_percent() -> float:
    try:
        import psutil
        return float(psutil.cpu_percent(interval=None))
    except Exception:
        return 0.0


def _ram_percent() -> float:
    try:
        import psutil
        return float(psutil.virtual_memory().percent)
    except Exception:
        return 0.0


def _disk_percent() -> float:
    try:
        import psutil
        root = os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"
        return float(psutil.disk_usage(root).percent)
    except Exception:
        return 0.0


def _battery_percent():
    try:
        import psutil
        battery = psutil.sensors_battery()
        return None if battery is None else float(battery.percent)
    except Exception:
        return None


class Bridge:
    """Talks to the Jarvis server in the background. Safe to leave stopped."""

    def __init__(self, config, run_tool=None, on_turn=None, log=None):
        self.cfg = config
        self.run_tool = run_tool
        self.on_turn = on_turn
        self.log = log or (lambda _msg: None)
        self.url = str(self._setting("bridge_url", DEFAULT_SERVER) or DEFAULT_SERVER).rstrip("/")
        self.key = self._resolve_key()
        self.enabled = bool(self._setting("bridge_enabled", True)) and bool(self.key)
        self.sync_jobs = bool(self._setting("bridge_jobs", False))
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._since = 0
        self._lock = threading.Lock()
        self._last_error = ""

    # ---------- settings ----------
    def _setting(self, name, default):
        try:
            return self.cfg.get(name, default)
        except Exception:
            return default

    def _resolve_key(self) -> str:
        for value in (self._setting("bridge_key", ""), os.environ.get("JARVIS_DESK_KEY", ""), _read_key_file()):
            if value and str(value).strip():
                return str(value).strip()
        return ""

    # ---------- http ----------
    def _request(self, path: str, payload=None, method: str = "") -> dict | None:
        data = None
        headers = {"x-agent-key": self.key, "accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["content-type"] = "application/json"
        request = urllib.request.Request(self.url + path, data=data, headers=headers,
                                         method=method or ("POST" if data else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code not in (401, 403):
                self._note(f"{path}: HTTP {exc.code}")
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self._note(f"{path}: {exc}")
            return None

    def _note(self, message: str) -> None:
        # One line per distinct problem, not one per tick.
        if message != self._last_error:
            self._last_error = message
            self.log("bridge: " + message)

    # ---------- what the rest of the program calls ----------
    def push_turn(self, role: str, text: str) -> None:
        """Send one chat line to the server so the phone shows it too."""
        if not self.enabled or not (text or "").strip():
            return
        threading.Thread(target=self._post_turn, args=(role, text), daemon=True).start()

    def _post_turn(self, role: str, text: str) -> None:
        self._request("/api/sync/turn", {"role": role, "text": text, "src": "pc", "ts": int(time.time() * 1000)})

    def start(self) -> None:
        if not self.enabled:
            if not self.key:
                self.log("bridge: no password yet (jarvis_desk_key.txt), staying offline")
            return
        for target, name in ((self._status_loop, "status"), (self._desk_loop, "desk"), (self._sync_loop, "sync")):
            thread = threading.Thread(target=target, name="jarvis-bridge-" + name, daemon=True)
            thread.start()
            self._threads.append(thread)
        if self.sync_jobs:
            thread = threading.Thread(target=self._jobs_loop, name="jarvis-bridge-jobs", daemon=True)
            thread.start()
            self._threads.append(thread)
        self.log(f"bridge: started ({self.url})")

    def stop(self) -> None:
        self._stop.set()

    # ---------- loops ----------
    def _status_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.push_status()
            except Exception as exc:
                self._note(f"status: {exc}")
            self._stop.wait(STATUS_EVERY)

    def push_status(self) -> None:
        payload = {
            "cpu": _cpu_percent(), "ram": _ram_percent(), "disk": _disk_percent(),
            "battery": _battery_percent(),
            "name": socket.gethostname(), "host": platform.node(),
        }
        self._request("/api/device", payload)

    def _desk_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._claim_desk()
            except Exception as exc:
                self._note(f"desk: {exc}")
            self._stop.wait(DESK_EVERY)

    def _claim_desk(self) -> None:
        answer = self._request("/api/desk/claim", {})
        job = (answer or {}).get("job")
        if not job:
            return
        ok, summary = self.run_desk(job)
        self._request("/api/desk/done", {"id": job.get("id"), "ok": bool(ok), "summary": str(summary)[:380]})

    def run_desk(self, job: dict) -> tuple[bool, str]:
        """Run one command that came from the phone."""
        action = str(job.get("action") or "").strip().lower()
        target = str(job.get("target") or "").strip()
        value = str(job.get("value") or "").strip()
        if self.run_tool is None:
            return False, "اللابتوب مش جاهز ينفذ دلوقتي"
        try:
            if action == "open_app":
                return self._tool("open_app", {"name": target})
            if action == "close_app":
                return self._tool("run_command", {"command": f'taskkill /IM "{target}" /F', "timeout": 20})
            if action == "media":
                return self._tool("media", {"action": target or value or "play_pause"})
            if action == "type":
                text = value or target
                return self._tool("type_text", {"text": text})
            if action == "screenshot":
                return self._screenshot()
            if action in ("volume", "focus"):
                return self._hotkey(action, target or value)
            return False, f"الأمر «{action}» مش مدعوم على اللابتوب"
        except Exception as exc:
            return False, f"فشل: {exc}"

    def _tool(self, name: str, args: dict) -> tuple[bool, str]:
        result = self.run_tool(name, args)
        text = result[0] if isinstance(result, (list, tuple)) else str(result)
        images = result[1] if isinstance(result, (list, tuple)) and len(result) > 1 else []
        if images:
            url = self._upload_image(images[0])
            if url:
                return True, f"{text} {url}".strip()
        ok = not any(word in str(text) for word in ("مقدرت", "مش مسموح", "مفيش أداة", "فشل"))
        return ok, str(text)

    def _upload_image(self, data: bytes) -> str:
        import base64
        payload = {"name": f"screen-{int(time.time())}.png", "b64": base64.b64encode(data).decode("ascii"), "mime": "image/png"}
        answer = self._request("/api/serve", payload)
        return str((answer or {}).get("url") or "")

    def _screenshot(self) -> tuple[bool, str]:
        return self._tool("screenshot", {})

    def _hotkey(self, action: str, target: str) -> tuple[bool, str]:
        """Volume and focus are a few key presses, no tool call needed."""
        try:
            import ctypes
            codes = {"up": 0xAF, "down": 0xAE, "mute": 0xAD}
            if action == "focus":
                for code in (0x5B, 0x44):   # Win + D
                    ctypes.windll.user32.keybd_event(code, 0, 0, 0)
                for code in (0x44, 0x5B):
                    ctypes.windll.user32.keybd_event(code, 0, 2, 0)
                return True, "قفلت الشاشة على الديسكتوب"
            steps = 2 if (target or "").lower() in ("", "up") else 0
            if (target or "").lower() == "mute":
                ctypes.windll.user32.keybd_event(codes["mute"], 0, 0, 0)
                ctypes.windll.user32.keybd_event(codes["mute"], 0, 2, 0)
                return True, "كتمت الصوت"
            code = codes["down"] if (target or "").lower() == "down" else codes["up"]
            for _ in range(2):
                ctypes.windll.user32.keybd_event(code, 0, 0, 0)
                ctypes.windll.user32.keybd_event(code, 0, 2, 0)
            return True, "ظبطت الصوت"
        except Exception as exc:
            return False, f"مقدرتش أظبط الصوت: {exc}"

    def _sync_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.pull_turns()
            except Exception as exc:
                self._note(f"sync: {exc}")
            self._stop.wait(SYNC_EVERY)

    def pull_turns(self) -> None:
        query = urllib.parse.urlencode({"since": int(self._since or 0)})
        answer = self._request("/api/sync/log?" + query)
        if not answer:
            return
        turns = answer.get("turns") or []
        newest = self._since
        for turn in turns:
            stamp = int(turn.get("ts") or 0)
            newest = max(newest, stamp)
            if turn.get("src") == "pc":
                continue                      # it came from here; do not echo it back
            text = str(turn.get("text") or "").strip()
            if not text or self.on_turn is None:
                continue
            try:
                self.on_turn(str(turn.get("role") or "assistant"), text)
            except Exception as exc:
                self._note(f"on_turn: {exc}")
        if newest:
            with self._lock:
                self._since = newest

    def _jobs_loop(self) -> None:
        while not self._stop.is_set():
            try:
                answer = self._request("/api/jobs/claim", {})
                job = (answer or {}).get("job")
                if job:
                    self._request("/api/jobs/done", {
                        "id": job.get("id"), "status": "failed",
                        "summary": "المشروع ده بيتنفذ على Cloud Shell. اللابتوب بيشوف الأوامر السريعة بس.",
                    })
            except Exception as exc:
                self._note(f"jobs: {exc}")
            self._stop.wait(60.0)


__all__ = ["Bridge", "DEFAULT_SERVER"]
