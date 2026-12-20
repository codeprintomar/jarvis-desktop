"""What Jarvis can actually do on the laptop.

Every function here is called by the brain through run_action(). Each returns a
short text result and, when the model needs to look at something, a list of PNG
images to attach to the next round.
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import safety

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0          # never flash a console
DETACHED_PROCESS = 0x00000008 if IS_WIN else 0
MAX_RESULT_CHARS = 4000

# Names the owner uses (Arabic or English) mapped to what Windows calls them.
APP_ALIASES = {
    "كروم": "chrome", "جوجل كروم": "chrome", "المتصفح": "chrome", "متصفح": "chrome",
    "chrome": "chrome", "google chrome": "chrome",
    "ايدج": "msedge", "إيدج": "msedge", "edge": "msedge",
    "فايرفوكس": "firefox", "firefox": "firefox",
    "كود": "code", "في كود": "code", "فيجوال ستوديو كود": "code", "vscode": "code",
    "visual studio code": "code", "vs code": "code",
    "تليجرام": "telegram", "تلجرام": "telegram", "telegram": "telegram",
    "واتساب": "whatsapp", "واتس اب": "whatsapp", "whatsapp": "whatsapp",
    "سبوتيفاي": "spotify", "سبوتيفى": "spotify", "spotify": "spotify",
    "وورد": "winword", "ورد": "winword", "word": "winword", "مايكروسوفت وورد": "winword",
    "اكسل": "excel", "إكسل": "excel", "excel": "excel", "اكسيل": "excel",
    "بوربوينت": "powerpnt", "باوردبوينت": "powerpnt", "powerpoint": "powerpnt",
    "نوت": "notepad", "نوتباد": "notepad", "notepad": "notepad", "المفكرة": "notepad",
    "الرسام": "mspaint", "paint": "mspaint", "رسام": "mspaint",
    "الحاسبة": "calc", "حاسبة": "calc", "الاله الحاسبة": "calc", "calculator": "calc",
    "الاعدادات": "ms-settings:", "الإعدادات": "ms-settings:", "settings": "ms-settings:",
    "المهام": "taskmgr", "task manager": "taskmgr", "مدير المهام": "taskmgr",
    "الملفات": "explorer", "الملف ات": "explorer", "file explorer": "explorer",
    "الويندوز": "explorer", "explorer": "explorer",
    "الطرفية": "wt", "تيرمنال": "wt", "terminal": "wt", "powershell": "powershell",
    "الكاميرا": "microsoft.windows.camera:", "camera": "microsoft.windows.camera:",
    "الالعاب": "ms-gamingoverlay:", "فوتوشوب": "photoshop", "photoshop": "photoshop",
    "ديسكورد": "discord", "discord": "discord", "زوم": "zoom", "zoom": "zoom",
    "تيليجرام ديسك توب": "telegram",
}

KNOWN_PATHS = {
    "chrome": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
               r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
               r"%LocalAppData%\Google\Chrome\Application\chrome.exe"],
    "msedge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
               r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"],
    "firefox": [r"%ProgramFiles%\Mozilla Firefox\firefox.exe",
                r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"],
    "code": [r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
             r"%ProgramFiles%\Microsoft VS Code\Code.exe"],
    "telegram": [r"%AppData%\Telegram Desktop\Telegram.exe",
                 r"%ProgramFiles%\Telegram Desktop\Telegram.exe"],
    "whatsapp": [r"%LocalAppData%\WhatsApp\WhatsApp.exe"],
    "spotify": [r"%AppData%\Spotify\Spotify.exe", r"%ProgramFiles%\Spotify\Spotify.exe"],
    "discord": [r"%LocalAppData%\Discord\Update.exe"],
    "winword": [r"%ProgramFiles%\Microsoft Office\root\Office16\WINWORD.EXE",
                r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\WINWORD.EXE"],
    "excel": [r"%ProgramFiles%\Microsoft Office\root\Office16\EXCEL.EXE",
              r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\EXCEL.EXE"],
    "powerpnt": [r"%ProgramFiles%\Microsoft Office\root\Office16\POWERPNT.EXE",
                 r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\POWERPNT.EXE"],
}

EXE_NAMES = {
    "chrome": "chrome.exe", "msedge": "msedge.exe", "firefox": "firefox.exe",
    "code": "code.cmd", "telegram": "Telegram.exe", "whatsapp": "WhatsApp.exe",
    "spotify": "Spotify.exe", "notepad": "notepad.exe", "calc": "calc.exe",
    "mspaint": "mspaint.exe", "taskmgr": "taskmgr.exe", "explorer": "explorer.exe",
    "wt": "wt.exe", "powershell": "powershell.exe", "winword": "WINWORD.EXE",
    "excel": "EXCEL.EXE", "powerpnt": "POWERPNT.EXE", "photoshop": "Photoshop.exe",
    "zoom": "Zoom.exe", "discord": "Discord.exe",
}

PROTOCOLS = ("ms-settings:", "microsoft.windows.camera:", "ms-gamingoverlay:",
             "ms-windows-store:", "ms-photos:", "mailto:")


# --------------------------------------------------------------- app opening

def _expand(path: str) -> str:
    return os.path.expandvars(path)


def _start_menu_match(name: str):
    if not IS_WIN or len(name) < 3:
        return None
    roots = [os.environ.get("ProgramData", ""), os.environ.get("APPDATA", "")]
    exact, partial = [], []
    for root in roots:
        if not root:
            continue
        base = Path(root) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if not base.is_dir():
            continue
        try:
            for lnk in base.rglob("*.lnk"):
                stem = lnk.stem.lower()
                if stem == name:
                    exact.append(lnk)
                elif name in stem:
                    partial.append(lnk)
        except OSError:
            continue
    chosen = (exact or partial)
    return str(chosen[0]) if chosen else None


def _app_paths_registry(exe_name: str):
    if not IS_WIN:
        return None
    try:
        import winreg
    except ImportError:
        return None
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
            with winreg.OpenKey(root, key_path) as key:
                value = str(winreg.QueryValueEx(key, "")[0]).strip().strip('"')
            if value and os.path.isfile(value):
                return value
        except OSError:
            continue
    return None


def resolve_app(raw_name: str):
    """Turn 'كروم' or 'chrome' into something that can be started."""
    name = (raw_name or "").strip().strip('"').lower()
    if not name:
        return None
    name = APP_ALIASES.get(name, name)
    if name.startswith(PROTOCOLS) or name.endswith(":"):
        return name
    for candidate in KNOWN_PATHS.get(name, []):
        full = _expand(candidate)
        if "%" not in full and os.path.isfile(full):
            return full
    exe = EXE_NAMES.get(name, name if name.endswith(".exe") else "")
    if exe:
        found = shutil.which(exe)
        if found:
            return found
        found = _app_paths_registry(exe)
        if found:
            return found
    found = _start_menu_match(name)
    if found:
        return found
    if not name.endswith((".exe", ".lnk")) and len(name) > 2:
        found = _start_menu_match(name + ".exe")
        if found:
            return found
    return None


def open_app(name: str) -> str:
    target = resolve_app(name)
    if not target:
        return (f"مش لاقي برنامج اسمه «{name}» على الجهاز. "
                "قوللي الاسم الإنجليزي أو مساره.")
    try:
        if target.startswith(PROTOCOLS) or target.endswith(":"):
            os.startfile(target)                      # type: ignore[attr-defined]
        elif target.lower().endswith(".lnk"):
            os.startfile(target)                      # type: ignore[attr-defined]
        else:
            subprocess.Popen([target], close_fds=True,
                             creationflags=DETACHED_PROCESS)
        return f"فتحت {Path(target).name}."
    except OSError as exc:
        return f"حاولت أفتح {target} بس حصل خطأ: {exc}"


def open_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        os.startfile(url)                             # type: ignore[attr-defined]
        return f"فتحت اللينك: {url}"
    except Exception as exc:
        return f"مقدرتش أفتح اللينك: {exc}"


# --------------------------------------------------------------- screen shot

def screenshot_png(all_screens: bool = True) -> bytes:
    from PIL import ImageGrab
    try:
        if IS_WIN:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass
        image = ImageGrab.grab(all_screens=all_screens)
    except Exception:
        image = ImageGrab.grab()
    if image.width > 1600:                            # keep the request small and fast
        ratio = 1600 / image.width
        image = image.resize((1600, int(image.height * ratio)))
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


# ------------------------------------------------------------ terminal work

def run_command(command: str, cwd: str = "", timeout: int = 90) -> str:
    command = (command or "").strip()
    if not command:
        return "مفيش أمر."
    workdir = cwd.strip() if cwd and os.path.isdir(os.path.expanduser(cwd)) else None
    try:
        completed = subprocess.run(
            command,
            shell=True,
            cwd=workdir,
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return f"الأمر خد أكتر من {timeout} ثانية ووقفنه."
    except OSError as exc:
        return f"مقدرتش أنفّذ الأمر: {exc}"
    out = (completed.stdout or b"").decode("utf-8", "replace").strip()
    err = (completed.stderr or b"").decode("utf-8", "replace").strip()
    parts = []
    if out:
        parts.append(out)
    if err:
        parts.append("[stderr] " + err)
    body = "\n".join(parts) or "(مفيش أي مخرجات)"
    if len(body) > MAX_RESULT_CHARS:
        body = body[:MAX_RESULT_CHARS] + "\n…(اتقص)"
    return f"(exit {completed.returncode})\n{body}"


# ---------------------------------------------------------------- file reads

TEXT_SUFFIXES = {".txt", ".md", ".py", ".js", ".json", ".csv", ".log", ".html",
                 ".css", ".xml", ".yml", ".yaml", ".ini", ".bat", ".sh", ".sql",
                 ".ts", ".jsx", ".tsx", ".java", ".c", ".cpp", ".h", ".cs"}


def _read_pdf(path: Path):
    text = ""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        chunks = []
        for page in reader.pages[:30]:
            chunks.append(page.extract_text() or "")
        text = "\n".join(chunks).strip()
    except Exception:
        text = ""
    if len(text) < 40:
        try:                                          # second opinion, then images
            import fitz
            doc = fitz.open(str(path))
            alt = "\n".join(doc[index].get_text()
                            for index in range(min(30, doc.page_count))).strip()
            doc.close()
            if len(alt) > len(text):
                text = alt
        except Exception:
            pass
    if len(text) >= 40:
        return text[:12000], []
    images = []
    try:
        import fitz                                    # PyMuPDF
        doc = fitz.open(str(path))
        for index in range(min(3, doc.page_count)):
            pix = doc[index].get_pixmap(dpi=130)
            images.append(pix.tobytes("png"))
        doc.close()
    except Exception:
        pass
    if images:
        return ("الملف PDF من غير نص مقروء (غالبًا صورة ممسوحة)، "
                "بعتّلك أول صفحاته كصور."), images
    return text[:12000] or "مقدرتش أقرأ الـ PDF ده.", []


def _read_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", "replace")
    except (KeyError, OSError, zipfile.BadZipFile):
        return "مقدرتش أفتح ملف الوورد ده."
    xml = re.sub(r"</w:p>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:12000]


def read_file(path: str):
    raw = (path or "").strip().strip('"')
    if not raw:
        return "مفيش مسار.", []
    candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not candidate.is_file():
        found = find_files(candidate.name)
        return (f"مش لاقي الملف: {raw}\n\n" + found), []
    suffix = candidate.suffix.lower()
    try:
        if suffix == ".pdf":
            return _read_pdf(candidate)
        if suffix == ".docx":
            return _read_docx(candidate), []
        if suffix in TEXT_SUFFIXES or suffix == "":
            text = candidate.read_text(encoding="utf-8", errors="replace")
            return text[:12000] or "(الملف فاضي)", []
        return (f"نوع الملف ({suffix}) مش مدعوم للقراءة المباشرة. "
                "أقدر أفتحه بالبرنامج بتاعه لو تحب."), []
    except OSError as exc:
        return f"مقدرتش أقرأ الملف: {exc}", []


def list_files(path: str = "", pattern: str = "") -> str:
    target = Path(os.path.expandvars(os.path.expanduser(path.strip() or "~")))
    if not target.is_dir():
        return f"مش لاقي الفولدر: {target}"
    try:
        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
    except OSError as exc:
        return f"مقدرتش أقرأ الفولدر: {exc}"
    if pattern:
        needle = pattern.lower()
        entries = [p for p in entries if needle in p.name.lower()]
    lines = [f"{p.name}/" if p.is_dir() else f"{p.name}" for p in entries[:60]]
    more = "" if len(entries) <= 60 else f"\n…وفي {len(entries) - 60} غيرهم"
    return f"{target}:\n" + "\n".join(lines) + more


def find_files(name: str, root: str = "") -> str:
    needle = (name or "").strip().lower()
    if not needle:
        return "مفيش اسم أدور عليه."
    roots = []
    if root:
        roots.append(Path(os.path.expandvars(os.path.expanduser(root))))
    else:
        home = Path.home()
        roots.extend([home / "Desktop", home / "Documents", home / "Downloads",
                      home / "OneDrive", home])
    seen = 0
    hits = []
    for base in roots:
        if not base.is_dir():
            continue
        for current, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith((".", "$"))][:40]
            seen += 1
            if seen > 8000:
                break
            for item in files:
                if needle in item.lower():
                    hits.append(os.path.join(current, item))
                    if len(hits) >= 20:
                        break
            if len(hits) >= 20:
                break
        if len(hits) >= 20:
            break
    if not hits:
        return f"مفيش ملف اسمه فيه «{name}» في الأماكن اللي دوّرت فيها."
    return "لقيت:\n" + "\n".join(hits)


# ------------------------------------------------------------- system things

def system_info() -> str:
    lines = [f"الجهاز: {platform.node()} — {platform.system()} {platform.release()}"]
    try:
        import datetime
        stamp = datetime.datetime.now().strftime("%A %d %B %Y|%I:%M %p")
        lines.append("الوقت: " + stamp.replace("|", " \u2014 "))
    except Exception:
        pass
    if IS_WIN:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = MEMORYSTATUSEX()
        status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            total = status.ullTotalPhys / 1024 ** 3
            free = status.ullAvailPhys / 1024 ** 3
            lines.append(f"الرام: {free:.1f} جيجا فاضية من {total:.1f} جيجا ({status.dwMemoryLoad}% مستخدم)")
        try:
            battery = ctypes.windll.kernel32.GetSystemMetrics(0)
            del battery
        except Exception:
            pass
        try:
            class POWER(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte), ("Reserved1", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            power = POWER()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
                state = "على الشاحن" if power.ACLineStatus == 1 else "على البطارية"
                lines.append(f"البطارية: {power.BatteryLifePercent}% ({state})")
        except Exception:
            pass
    try:
        total, used, free = shutil.disk_usage(str(Path.home()))
        lines.append(f"قرص C: {free / 1024 ** 3:.1f} جيجا فاضية من {total / 1024 ** 3:.1f}")
    except OSError:
        pass
    return "\n".join(lines)


def _press_key(code: int, times: int = 1) -> None:
    if not IS_WIN:
        return
    for _ in range(times):
        ctypes.windll.user32.keybd_event(code, 0, 0, 0)
        ctypes.windll.user32.keybd_event(code, 0, 2, 0)
        time.sleep(0.05)


MEDIA_KEYS = {"play": 0xB3, "pause": 0xB3, "next": 0xB0, "prev": 0xB1,
              "mute": 0xAD, "volume_up": 0xAF, "volume_down": 0xAE}


def media_action(action: str) -> str:
    action = (action or "").strip().lower().replace(" ", "_")
    if action in ("volume_up", "up", "اعلى", "أعلى"):
        _press_key(0xAF, 5)
        return "علّيت الصوت."
    if action in ("volume_down", "down", "اوطى", "أوطى"):
        _press_key(0xAE, 5)
        return "وطّيت الصوت."
    if action in ("mute", "اسكت", "كتم"):
        _press_key(0xAD)
        return "عملت كتم."
    code = MEDIA_KEYS.get(action)
    if not code:
        return "مش فاهم أمر الوسائط ده."
    _press_key(code)
    return f"نفّذت {action}."


def lock_pc() -> str:
    if IS_WIN:
        ctypes.windll.user32.LockWorkStation()
        return "قفلت الجهاز."
    return "قفل الجهاز على ويندوز بس."


def clipboard_get() -> str:
    if not IS_WIN:
        return "الكليبورد على ويندوز بس."
    try:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        if not user32.OpenClipboard(None):
            return "الكليبورد مشغول."
        try:
            handle = user32.GetClipboardData(13)      # CF_UNICODETEXT
            if not handle:
                return "(الكليبورد فاضي)"
            pointer = kernel32.GlobalLock(handle)
            try:
                return ctypes.wstring_at(pointer)[:6000]
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception as exc:
        return f"مقدرتش أقرأ الكليبورد: {exc}"


def clipboard_set(text: str) -> str:
    if not IS_WIN:
        return "الكليبورد على ويندوز بس."
    try:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        data = str(text or "")
        if not user32.OpenClipboard(None):
            return "الكليبورد مشغول."
        try:
            user32.EmptyClipboard()
            size = (len(data) + 1) * ctypes.sizeof(ctypes.c_wchar)
            handle = kernel32.GlobalAlloc(0x0042, size)
            pointer = kernel32.GlobalLock(handle)
            ctypes.memmove(pointer, ctypes.create_unicode_buffer(data), size)
            kernel32.GlobalUnlock(handle)
            user32.SetClipboardData(13, handle)
        finally:
            user32.CloseClipboard()
        return "نسخت على الكليبورد."
    except Exception as exc:
        return f"مقدرتش أكتب على الكليبورد: {exc}"


# ------------------------------------------------------------------ autostart

def autostart_path():
    return Path(os.environ.get("APPDATA", Path.home())) / \
        "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Jarvis.lnk"


def set_autostart(enable: bool, exe_path: str = "") -> str:
    """Start with Windows, done with the Startup folder so no admin is needed."""
    if not IS_WIN:
        return "التشغيل مع ويندوز على ويندوز بس."
    target = exe_path or (sys.executable if getattr(sys, "frozen", False)
                          else str(Path(__file__).resolve().parent / "Jarvis.exe"))
    link = autostart_path()
    try:
        if enable:
            link.parent.mkdir(parents=True, exist_ok=True)
            script = (
                "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%s');"
                "$s.TargetPath='%s';$s.Arguments='--tray';$s.WorkingDirectory='%s';$s.Save()"
                % (str(link), target, str(Path(target).parent))
            )
            subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden",
                            "-Command", script],
                           creationflags=CREATE_NO_WINDOW, capture_output=True, timeout=30)
            return "تمام، هفتح مع الويندوز."
        if link.exists():
            link.unlink()
        return "شلت التشغيل التلقائي."
    except OSError as exc:
        return f"مش عارف أظبط التشغيل التلقائي: {exc}"


def autostart_enabled() -> bool:
    try:
        return autostart_path().exists()
    except OSError:
        return False


# ---------------------------------------------------------------- dispatcher

# Anything here changes the machine, so it always needs the owner's yes - no
# matter whether the request came from him or from a page the model read.
MUTATING = {
    "open_app": "هيفتح برنامج على الجهاز",
    "open_url": "هيفتح لينك في المتصفح",
    "run_command": "هينفّذ أمر في التيرمنال",
    "media": "هيتحكم في الصوت أو الوسائط",
    "lock_pc": "هيقفل الجهاز",
    "clipboard_set": "هيكتب نص على الكليبورد",
    "set_autostart": "هيغيّر التشغيل التلقائي",
    "write_file": "هيكتب ملف على الجهاز",
}

# Never available to a remote (Telegram) request.
REMOTE_BLOCKED = {"look_screen", "run_command", "open_app", "open_url", "media",
                  "lock_pc", "clipboard_set", "set_autostart", "write_file"}


def describe_target(name: str, args: dict) -> str:
    args = args or {}
    if name == "open_app":
        return str(args.get("name", ""))
    if name == "open_url":
        return str(args.get("url", ""))
    if name == "run_command":
        return str(args.get("command", ""))
    if name == "clipboard_set":
        return str(args.get("text", ""))[:300]
    if name == "media":
        return str(args.get("action", ""))
    if name == "write_file":
        return str(args.get("path", ""))
    return ""


def run_action(name: str, args: dict, confirm_cb=None, origin: str = "local",
               allow_mutations: bool = True):
    """Run one tool call from the model. Returns (text, images)."""
    args = args or {}
    name = (name or "").strip()

    if origin != "local" and name in REMOTE_BLOCKED:
        return "الأمر ده مش مسموح من تليجرام. نفّذه من اللابتوب.", []
    if name in MUTATING:
        if not allow_mutations:
            return "التنفيذ مقفول دلوقتي.", []
        if confirm_cb is not None:
            if not confirm_cb(MUTATING[name], describe_target(name, args)):
                return "المستخدم رفض التنفيذ، فمش هنفّذه.", []
        elif origin != "local":
            return "محتاج تأكيد من صاحب الجهاز، ومفيش حد موجود يأكده.", []

    if name == "open_app":
        return open_app(str(args.get("name", ""))), []
    if name == "open_url":
        return open_url(str(args.get("url", ""))), []
    if name in ("look_screen", "screenshot", "read_screen"):
        try:
            return "خدت سكرين شوت للشاشة الحالية.", [screenshot_png()]
        except Exception as exc:
            return f"مقدرتش آخد سكرين شوت: {exc}", []
    if name == "run_command":
        command = str(args.get("command", "")).strip()
        return run_command(command, str(args.get("cwd", "")),
                           int(args.get("timeout", 90) or 90)), []
    if name == "read_file":
        return read_file(str(args.get("path", "")))
    if name == "list_files":
        return list_files(str(args.get("path", "")), str(args.get("pattern", ""))), []
    if name == "find_files":
        return find_files(str(args.get("name", "")), str(args.get("root", ""))), []
    if name == "system_info":
        return system_info(), []
    if name == "media":
        return media_action(str(args.get("action", ""))), []
    if name == "lock_pc":
        return lock_pc(), []
    if name == "clipboard_get":
        return clipboard_get(), []
    if name == "clipboard_set":
        return clipboard_set(str(args.get("text", ""))), []
    if name == "write_file":
        path = str(args.get("path", "")).strip().strip('"')
        content = str(args.get("content", ""))
        if not path:
            return "مفيش مسار.", []
        target = Path(os.path.expandvars(os.path.expanduser(path)))
        if not target.is_absolute():
            target = Path.home() / "Desktop" / target
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return f"مقدرتش أكتب الملف: {exc}", []
        return f"كتبت الملف: {target}", []
    if name == "remember":
        from config import add_fact
        return add_fact(str(args.get("text", ""))), []
    if name == "recall":
        from config import search_memory
        hits = search_memory(str(args.get("query", "")))
        return ("\n".join("- " + h for h in hits) or "مفيش حاجة محفوظة عن ده."), []
    return f"مفيش أداة اسمها «{name}».", []
