"""The extras: device numbers, spreadsheets, reports, Spotify, file search,
smart reminders and the morning briefing.

Everything that changes something (writing a file, opening Spotify) is still
gated by the owner's confirmation in tools.py / integrations.py.
"""
from __future__ import annotations

import csv
import datetime
import os
import re
import shutil
import subprocess
import threading
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import integrations
from config import log

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0


# --------------------------------------------------------------- device numbers

def _cpu_percent() -> float:
    try:
        import psutil
        return float(psutil.cpu_percent(interval=0.3))
    except Exception:
        return -1.0


def _ram() -> tuple:
    try:
        import psutil
        memory = psutil.virtual_memory()
        return memory.percent, memory.used / 1024 ** 3, memory.total / 1024 ** 3
    except Exception:
        return -1.0, 0.0, 0.0


def _gpu() -> str:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=6, creationflags=CREATE_NO_WINDOW)
        text = (result.stdout or b"").decode("utf-8", "replace").strip()
        if text:
            name, util, used, total = [part.strip() for part in text.split(",")[:4]]
            return f"{name}: {util}% استخدام، {used}/{total} ميجا"
    except Exception:
        pass
    return "مفيش كارت NVIDIA ظاهر (أو مفيش تعريف nvidia-smi)"


def device_status() -> str:
    cpu = _cpu_percent()
    ram_percent, ram_used, ram_total = _ram()
    lines = ["حالة الجهاز:"]
    lines.append(f"• المعالج: {cpu:.0f}%" if cpu >= 0 else "• المعالج: مش متاح")
    if ram_percent >= 0:
        lines.append(f"• الرام: {ram_percent:.0f}% ({ram_used:.1f} من {ram_total:.1f} جيجا)")
    try:
        total, used, free = shutil.disk_usage(str(Path.home().anchor or "/"))
        lines.append(f"• القرص {Path.home().anchor}: {free / 1024 ** 3:.1f} جيجا فاضية "
                     f"من {total / 1024 ** 3:.1f}")
    except OSError:
        pass
    lines.append("• الكارت: " + _gpu())
    return "\n".join(lines)


def heavy_warning() -> str:
    """A short line when the machine is under pressure, else ''."""
    cpu = _cpu_percent()
    ram_percent, ram_used, ram_total = _ram()
    if ram_percent >= 90:
        return f"الرام مشغولة جدًا ({ram_percent:.0f}% — {ram_used:.1f}/{ram_total:.1f} جيجا)"
    if cpu >= 92:
        return f"المعالج مشغول جدًا ({cpu:.0f}%)"
    return ""


# ---------------------------------------------------------------- spreadsheets

def _xlsx_rows(path: Path, limit: int = 200) -> list:
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    try:
        with zipfile.ZipFile(path) as archive:
            shared = []
            if "xl/sharedStrings.xml" in archive.namelist():
                root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
                for item in root.findall(f"{namespace}si"):
                    shared.append("".join(node.text or "" for node in item.iter(f"{namespace}t")))
            sheet_name = next((name for name in archive.namelist()
                               if name.startswith("xl/worksheets/sheet")), None)
            if not sheet_name:
                return []
            root = ElementTree.fromstring(archive.read(sheet_name))
            rows = []
            for row in root.iter(f"{namespace}row"):
                cells = []
                for cell in row.findall(f"{namespace}c"):
                    value = cell.find(f"{namespace}v")
                    text = value.text if value is not None else ""
                    if cell.get("t") == "s" and text and text.isdigit():
                        index = int(text)
                        text = shared[index] if index < len(shared) else ""
                    cells.append(text or "")
                rows.append(cells)
                if len(rows) >= limit:
                    break
            return rows
    except (KeyError, OSError, ElementTree.ParseError, zipfile.BadZipFile) as exc:
        raise ValueError(f"مقدرتش أقرا ملف الإكسل: {exc}")


def read_table(path: str, limit: int = 40) -> str:
    target = Path(os.path.expandvars(os.path.expanduser((path or "").strip().strip('"'))))
    if not target.is_file():
        return f"مش لاقي الملف: {target}"
    suffix = target.suffix.lower()
    try:
        if suffix == ".csv":
            with open(target, "r", encoding="utf-8", errors="replace", newline="") as handle:
                rows = [row for _, row in zip(range(limit), csv.reader(handle))]
        elif suffix in (".xlsx", ".xlsm"):
            rows = _xlsx_rows(target, limit)
        else:
            return f"نوع الملف {suffix} مش جدول. أقدر أقراه كملف عادي."
    except ValueError as exc:
        return str(exc)
    except OSError as exc:
        return f"مقدرتش أقرا الملف: {exc}"
    if not rows:
        return "الملف فاضي."
    lines = [f"{target.name} — أول {len(rows)} صف:"]
    for row in rows[:limit]:
        lines.append(" | ".join((cell or "")[:40] for cell in row[:8]))
    return "\n".join(lines)


# -------------------------------------------------------------- file searching

def search_in_files(folder: str, text: str, limit: int = 15) -> str:
    needle = (text or "").strip().lower()
    if not needle:
        return "مفيش كلمة أدور بيها."
    root = Path(os.path.expandvars(os.path.expanduser((folder or "").strip() or "~")))
    if not root.is_dir():
        return f"مش لاقي الفولدر: {root}"
    import tools as toolmod
    hits = []
    scanned = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith((".", "$", "node_modules",
                                                        "__pycache__"))][:25]
        for name in files:
            if len(hits) >= limit or scanned > 400:
                break
            path = Path(current) / name
            if path.suffix.lower() not in {".txt", ".md", ".py", ".js", ".json", ".csv",
                                           ".pdf", ".docx", ".html", ".log", ".xlsx"}:
                continue
            scanned += 1
            try:
                body, _images = toolmod.read_file(str(path))
            except Exception:
                continue
            low = (body or "").lower()
            index = low.find(needle)
            if index == -1:
                continue
            start = max(0, index - 60)
            snippet = " ".join((body[start:index + 140] or "").split())
            hits.append(f"{path}\n   …{snippet}…")
    if not hits:
        return f"مفيش ملفات فيها «{text}» في {root}."
    return "لقيت «{}» في {} ملف:\n".format(text, len(hits)) + "\n".join(hits)


# -------------------------------------------------------------------- reports

def make_report(title: str, lines: list, path: str = "") -> str:
    """A clean PDF next to the desktop, with the title and one line per row."""
    import fitz
    title = (title or "تقرير").strip()
    body = [str(item) for item in (lines or []) if str(item).strip()]
    if not body:
        return "مفيش محتوى أعمله تقرير."
    if path:
        target = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    else:
        safe = re.sub(r"[^\w\u0600-\u06FF -]", "", title)[:40] or "report"
        target = Path.home() / "Desktop" / (safe + ".pdf")
    if not target.is_absolute():
        target = Path.home() / "Desktop" / target
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    page = doc.new_page()
    y = 60
    page.insert_text((50, y), title, fontsize=18, fontname="helv")
    y += 34
    for line in body:
        for chunk in _wrap(line, 90):
            if y > 780:
                page = doc.new_page()
                y = 60
            page.insert_text((50, y), chunk, fontsize=11, fontname="helv")
            y += 16
    doc.save(str(target))
    doc.close()
    return f"عملت التقرير: {target}"


def _wrap(text: str, width: int) -> list:
    words = text.split()
    lines, current = [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)
    return lines or [""]


def make_csv(rows: list, path: str = "") -> str:
    target = Path(path) if path else Path.home() / "Desktop" / "jarvis-report.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        for row in rows or []:
            writer.writerow(row if isinstance(row, (list, tuple)) else [row])
    return f"عملت ملف الإكسل: {target}"


# -------------------------------------------------------------------- spotify

def spotify_play(query: str = "") -> str:
    query = (query or "").strip()
    try:
        if query:
            os.startfile("spotify:search:" + query)     # type: ignore[attr-defined]
        else:
            os.startfile("spotify:")                    # type: ignore[attr-defined]
    except Exception as exc:
        return f"مقدرتش أفتح سبوتيفاي: {exc}"
    import tools as toolmod
    toolmod.media_action("play")
    return ("فتحت سبوتيفاي على «{}» وشغّلت. لو مش شغال دوس play جوه التطبيق."
            .format(query) if query else "فتحت سبوتيفاي وشغّلت.")


# ------------------------------------------------------------------ briefing

def morning_briefing(config) -> str:
    parts = []
    try:
        parts.append(integrations.calendar_today({}, config))
    except Exception as exc:
        parts.append(f"(الكالندر: {exc})")
    try:
        parts.append(integrations.todoery_today({}, config))
    except Exception as exc:
        parts.append(f"(تودوري: {exc})")
    warning = heavy_warning()
    if warning:
        parts.append("على الجهاز: " + warning)
    return "\n\n".join(parts)


# --------------------------------------------------------------- smart alerts

class ReminderWatch(threading.Thread):
    """Looks at his calendar and his tasks and pings the tray when something is close."""

    def __init__(self, config, notify, interval: int = 240) -> None:
        super().__init__(daemon=True)
        self.config = config
        self.notify = notify
        self.interval = interval
        self._seen: set = set()
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                log(f"reminder tick failed: {exc}")
            self._stop.wait(self.interval)

    def _tick(self) -> None:
        if not self.config.get("reminders_enabled"):
            return
        now = datetime.datetime.now()
        try:
            events = integrations._events(self.config, 1)
        except Exception:
            events = []
        for event in events:
            if event.get("all_day"):
                continue
            start = event["start"]
            minutes = (start - now).total_seconds() / 60
            if 0 < minutes <= 45:
                key = f"event:{start:%Y-%m-%d %H:%M}:{event.get('title')}"
                if key in self._seen:
                    continue
                self._seen.add(key)
                self.notify("فاضل {} دقيقة على «{}»".format(int(minutes), event.get("title")))
        # tasks with a time today: a nudge half an hour before
        try:
            tasks = integrations._todoery_tasks(self.config)
        except Exception:
            tasks = []
        for task in tasks:
            if not isinstance(task, dict) or task.get("done"):
                continue
            if integrations._due_date(task) != now.date():
                continue
            raw_time = task.get("time")
            if raw_time in (None, ""):
                continue
            try:
                start = datetime.datetime.combine(now.date(), datetime.time(0)) + \
                    datetime.timedelta(minutes=int(raw_time))
            except (TypeError, ValueError):
                continue
            minutes = (start - now).total_seconds() / 60
            if 0 < minutes <= 30:
                key = f"task:{start:%Y-%m-%d %H:%M}:{task.get('id')}"
                if key in self._seen:
                    continue
                self._seen.add(key)
                self.notify("فاضل {} دقيقة على «{}»".format(int(minutes),
                                                           task.get("title") or "مهمة"))

        warning = heavy_warning()
        if warning:
            key = "heavy:" + now.strftime("%Y-%m-%d %H")
            if key not in self._seen:
                self._seen.add(key)
                self.notify(warning)
        if len(self._seen) > 500:
            self._seen = set(list(self._seen)[-200:])


# --------------------------------------------------------------- open programs

def _window_titles(limit: int = 20) -> list[str]:
    """The windows the owner can actually see, front-most first on Windows."""
    if not IS_WIN:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        titles: list[str] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def callback(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length:
                    buffer = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buffer, length + 1)
                    title = buffer.value.strip()
                    if title and title not in titles:
                        titles.append(title)
            return True

        user32.EnumWindows(callback, 0)
        return titles[:limit]
    except Exception as exc:
        log(f"window list failed: {exc}")
        return []


def foreground_app() -> str:
    if not IS_WIN:
        return ""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value.strip()
    except Exception:
        return ""


def open_apps(limit: int = 10) -> str:
    titles = _window_titles(limit + 4)
    front = foreground_app()
    if not titles:
        return "مش شايف نوافذ مفتوحة (أو مش قادر أقراها على النظام ده)."
    lines = []
    if front:
        lines.append(f"قدامك دلوقتي: {front}")
    others = [title for title in titles if title != front][:limit]
    if others:
        lines.append("ومفتوح كمان: " + "، ".join(others))
    return "\n".join(lines)


# ------------------------------------------------------------------ smart search

LOCAL_ROOTS = ("Desktop", "Documents", "Downloads", "Pictures")
TEXT_SUFFIXES = {".txt", ".md", ".py", ".js", ".json", ".csv", ".pdf", ".docx",
                 ".html", ".log", ".xlsx", ".ts", ".java", ".cpp"}


def _local_roots(folder: str = "") -> list[Path]:
    if folder:
        return [Path(os.path.expandvars(os.path.expanduser(folder)))]
    home = Path.home()
    roots = [home / name for name in LOCAL_ROOTS if (home / name).is_dir()]
    return roots or [home]


def search_local(query: str, folder: str = "", limit: int = 6) -> list[str]:
    """Files whose name matches, then files whose text matches."""
    needle = (query or "").strip().lower()
    if not needle:
        return []
    import tools as toolmod
    by_name: list[str] = []
    by_text: list[str] = []
    scanned = 0
    for root in _local_roots(folder):
        if not root.is_dir():
            continue
        for current, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith((".", "$", "node_modules",
                                                            "__pycache__", "AppData"))][:20]
            for name in files:
                if len(by_name) + len(by_text) >= limit or scanned > 600:
                    break
                path = Path(current) / name
                if needle in name.lower():
                    by_name.append(f"{path}  (بالاسم)")
                    continue
                if path.suffix.lower() not in TEXT_SUFFIXES:
                    continue
                scanned += 1
                try:
                    body, _images = toolmod.read_file(str(path))
                except Exception:
                    continue
                index = (body or "").lower().find(needle)
                if index >= 0:
                    snippet = " ".join((body[max(0, index - 40):index + 120] or "").split())
                    by_text.append(f"{path}\n   …{snippet}…")
    return (by_name + by_text)[:limit]


def smart_search(query: str, folder: str = "", web: bool = True, limit: int = 5) -> str:
    """One search: the laptop and the web, in one answer."""
    query = (query or "").strip()
    if not query:
        return "اكتب الكلمة اللي أدور بيها."
    lines = [f"بحث عن «{query}»:"]
    local = search_local(query, folder, limit)
    lines.append("\nعلى اللابتوب:")
    lines.extend(local or ["   مفيش ملفات فيها الكلمة دي."])
    if web:
        lines.append("\nعلى النت:")
        try:
            import browsing
            hits = browsing.web_search(query, limit)
            if hits:
                for hit in hits:
                    lines.append(f"   {hit.get('title')}\n      {hit.get('url')}")
            else:
                lines.append("   مفيش نتايج.")
        except Exception as exc:
            lines.append(f"   البحث على النت فشل: {exc}")
    return "\n".join(lines)


# ------------------------------------------------------------ word documents

def make_docx(title: str, lines: list, path: str = "") -> str:
    """A real Word file, written with the standard library only."""
    from xml.sax.saxutils import escape
    title = (title or "مستند").strip()
    body_lines = [str(item) for item in (lines or []) if str(item).strip()]
    if path:
        target = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    else:
        safe = re.sub(r"[^\w\u0600-\u06FF -]", "", title)[:40] or "document"
        target = Path.home() / "Desktop" / (safe + ".docx")
    target.parent.mkdir(parents=True, exist_ok=True)

    paragraphs = [title] + body_lines
    chunks = []
    for index, text in enumerate(paragraphs):
        props = '<w:pPr><w:b/><w:sz w:val="32"/></w:pPr>' if index == 0 else ""
        chunks.append(f'<w:p>{props}<w:r><w:rPr><w:rtl/></w:rPr>'
                      f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main"><w:body>' + "".join(chunks) +
                '<w:sectPr/></w:body></w:document>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                     'content-types"><Default Extension="rels" ContentType="application/'
                     'vnd.openxmlformats-package.relationships+xml"/><Default Extension='
                     '"xml" ContentType="application/xml"/><Override PartName="/word/'
                     'document.xml" ContentType="application/vnd.openxmlformats-'
                     'officedocument.wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
            'relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats'
            '.org/officeDocument/2006/relationships/officeDocument" Target="word/'
            'document.xml"/></Relationships>')
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("[Content_Types].xml", content_types)
            bundle.writestr("_rels/.rels", rels)
            bundle.writestr("word/document.xml", document)
    except Exception as exc:
        return f"مقدرتش أكتب الملف: {exc}"
    return f"كتبت ملف وورد: {target}"


# ----------------------------------------------------------- command center

def ai_status(config) -> str:
    """Which of the free services are actually configured."""
    def mark(value) -> str:
        return "مظبوط ✓" if (value or "").strip() else "مش مظبوط ✗"

    return "\n".join([
        f"Groq: {mark(config.get('groq_key'))}",
        f"Gemini: {mark(config.get('gemini_key'))}",
        f"ElevenLabs: {mark(config.get('eleven_key'))}",
        f"الميل: {mark(config.get('gmail_app_password'))}",
        f"تودوري: {mark(config.get('todoery_key'))}",
        f"تليجرام: {mark(config.get('telegram_token'))}",
    ])


def command_center(config=None) -> str:
    """One panel's worth of state: device, programs, services, activity."""
    import config as config_module
    parts = ["حالة الجهاز:", device_status(), "", "البرامج المفتوحة:", open_apps(6)]
    if config is not None:
        parts += ["", "الخدمات:", ai_status(config)]
    parts += ["", "آخر اللي عملته:"]
    try:
        recent = config_module.recent_activity(5)
    except Exception:
        recent = []
    if recent:
        for item in recent:
            parts.append(f"   {item.get('at', '')}  {item.get('text', '')[:90]}")
    else:
        parts.append("   لسه مفيش حاجة.")
    return "\n".join(parts)


# ------------------------------------------------------------- self-diagnostics

def diagnose(config) -> str:
    """Check Jarvis's own parts and say what to fix, in plain words."""
    import config as config_module
    problems = []
    lines = ["فحص جارفيس:"]

    lines.append(f"- النسخة: {config_module.VERSION}")
    folder = config_module.data_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        lines.append(f"- ملفاتك: {folder} (الكتابة شغالة ✓)")
    except Exception as exc:
        problems.append("مجلد الإعدادات مش قابل للكتابة — شغّل البرنامج من فولدر عادي.")
        lines.append(f"- ملفاتك: {folder} (مش قادر أكتب ✗ — {exc})")

    for name, path in (("الإعدادات", config_module.config_path()),
                       ("الذاكرة", config_module.memory_path())):
        size = path.stat().st_size if path.is_file() else 0
        lines.append(f"- {name}: {'موجود' if size else 'لسه فاضي'} ({size} بايت)")

    try:
        log_size = config_module.log_path().stat().st_size // 1024
        lines.append(f"- اللوج: {log_size} كيلوبايت")
    except Exception:
        pass

    keys = ai_status(config)
    lines.append("- الخدمات:\n" + "\n".join("    " + row for row in keys.splitlines()))
    if not (config.get("groq_key") or "").strip() and not (config.get("gemini_key") or "").strip():
        problems.append("مفيش مفتاح Groq ولا Gemini — من غيرهم مفيش ردود. الإعدادات ← المفاتيح.")
    if not (config.get("eleven_key") or "").strip():
        problems.append("مفتاح ElevenLabs فاضي — هيستخدم صوت الجهاز بدل الصوت الطبيعي.")

    try:
        import sounddevice
        devices = sounddevice.query_devices()
        inputs = [d for d in devices if d.get("max_input_channels", 0) > 0]
        lines.append(f"- المايك: {len(inputs)} جهاز متاح ✓" if inputs
                     else "- المايك: مفيش مايك متاح ✗")
        if not inputs:
            problems.append("مفيش مايك — الكلام بالصوت مش هيشتغل، اكتب بس.")
    except Exception as exc:
        lines.append(f"- المايك: مش قادر أتحقق ({str(exc)[:60]})")

    try:
        import speech
        left = speech.remaining(config)
        lines.append(f"- رصيد ElevenLabs الشهر ده: {left} حرف")
        if left <= 0 and (config.get("eleven_key") or "").strip():
            problems.append("رصيد ElevenLabs خلص — الصوت هيرجع لصوت الجهاز لحد الشهر الجاي.")
    except Exception:
        pass

    telegram = (config.get("telegram_token") or "").strip()
    bound = (config.get("telegram_chat_id") or "").strip()
    if telegram:
        lines.append(f"- تليجرام: البوت مظبوط، الشات المربوط: {bound or 'لسه مفيش'}")
        if not bound:
            problems.append("تليجرام مظبوط بس مفيش شات موافق عليه — الإعدادات ← تليجرام ← وافق.")
    else:
        lines.append("- تليجرام: مش مظبوط")

    try:
        usage = shutil.disk_usage(str(Path.home()))
        free = usage.free / (1024 ** 3)
        lines.append(f"- مساحة فاضية على C: {free:.1f} جيجا")
        if free < 2:
            problems.append("المساحة على الجهاز خلصت تقريبًا — نضّف شوية قبل أي تحديث.")
    except Exception:
        pass

    lines.append("")
    if problems:
        lines.append("محتاج تظبيط:")
        lines += [f"   • {item}" for item in problems]
    else:
        lines.append("كل حاجة مظبوطة ✓")
    return "\n".join(lines)


# ------------------------------------------------------------ clipboard history

def remember_clipboard(text: str, limit: int = 30) -> None:
    import config as config_module
    text = (text or "").strip()
    if not text:
        return
    try:
        data = config_module.load_memory()
        items = data.get("clipboard") or []
        if items and items[-1].get("text") == text:
            return
        items.append({"at": config_module._now(), "text": text[:2000]})
        data["clipboard"] = items[-limit:]
        config_module.save_memory(data)
    except Exception:
        pass


def clipboard_history(query: str = "", limit: int = 8) -> str:
    import config as config_module
    data = config_module.load_memory()
    items = [item for item in (data.get("clipboard") or []) if isinstance(item, dict)]
    needle = (query or "").strip().lower()
    if needle:
        items = [item for item in items if needle in (item.get("text") or "").lower()]
    if not items:
        return "مفيش حاجة في تاريخ الكليبورد" + (f" فيها «{query}»." if needle else ".")
    lines = [f"آخر {min(limit, len(items))} حاجة اتنسخت:"]
    for index, item in enumerate(reversed(items[-limit:]), 1):
        snippet = " ".join((item.get("text") or "").split())[:120]
        lines.append(f"{index}. {snippet}")
    return "\n".join(lines)
