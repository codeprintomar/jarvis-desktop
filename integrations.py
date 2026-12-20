"""The things Jarvis can reach outside this laptop.

Each integration is a small function registered in one place, so adding another
one later is a new function and a line of text for the model, not a new build of
the whole program. Everything reads; nothing here writes to an account.

Todoery  - his phone's to-do list, read through the same link key the desktop
           to-do program uses (a bearer token against his Cloudflare worker).
Calendar - his Google Calendar, read through the private iCal address he pastes
           into the settings (no OAuth app, no client secret to ship).
Telegram - a message to his phone through his own bot.
"""
from __future__ import annotations

import datetime
import json
import re
import urllib.error
import urllib.parse
import urllib.request

TODOERY_BASE = "https://todoery.jarvis-c6dff1.workers.dev"
TIMEOUT = 20

REGISTRY: dict[str, dict] = {}

# Tools that change something outside this laptop. They always ask the owner
# first, and a Telegram request can never run them.
MUTATING = {
    "todoery_add": "هيضيف مهمة في تودوري",
    "todoery_complete": "هيعلّم مهمة في تودوري إنها خلصت",
    "todoery_delete": "هيمسح مهمة من تودوري",
    "send_telegram": "هيبعت رسالة تليجرام",
    "open_web": "هيفتح المتصفح",
    "youtube_open": "هيفتح فيديو على يوتيوب",
    "spotify_play": "هيفتح سبوتيفاي ويشغّل",
    "make_report": "هيكتب ملف PDF على الجهاز",
    "make_csv": "هيكتب ملف CSV على الجهاز",
    "write_file": "هيكتب ملف على الجهاز",
    "write_doc": "هيكتب ملف وورد على الجهاز",
}


def tool(name: str, signature: str, description: str):
    def register(function):
        REGISTRY[name] = {"fn": function, "signature": signature,
                          "description": description}
        return function
    return register


def catalogue() -> str:
    lines = []
    for name, entry in REGISTRY.items():
        lines.append(f"- {entry['signature']:<26} {entry['description']}")
    return chr(10).join(lines)


def describe(name: str, args: dict) -> str:
    args = args or {}
    for key in ("title", "query", "target", "url", "text", "name"):
        if args.get(key):
            return str(args[key])[:300]
    return ""


def run(name: str, args: dict, config, origin: str = "local", confirm_cb=None):
    entry = REGISTRY.get(name)
    if entry is None:
        return None
    if name in MUTATING:
        if origin != "local":
            return "الأمر ده مش مسموح من تليجرام. نفّذه من اللابتوب."
        if confirm_cb is not None and not confirm_cb(MUTATING[name], describe(name, args)):
            return "المستخدم رفض التنفيذ، فمش هنفّذه."
    return entry["fn"](args or {}, config)


def _get_json(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers={
        "Accept": "application/json", "User-Agent": "jarvis-desktop/1.2", **headers})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


# ------------------------------------------------------------------- todoery

UA = "JarvisDesktop/1.4 (Windows)"


def _todoery_request(config, method: str, path: str, payload: dict | None = None):
    key = (config.get("todoery_key") or "").strip()
    if not key:
        raise ValueError("مفيش مفتاح ربط لتودوري. افتح الإعدادات والصاق «مفتاح تودوري».")
    base = (config.get("todoery_base") or TODOERY_BASE).strip().rstrip("/")
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json",
               "User-Agent": UA}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read().decode("utf-8", "replace")
        return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError("تودوري رفض المفتاح أو الطلب (Cloudflare). اتأكد من المفتاح "
                             "في الإعدادات.")
        if exc.code == 404:
            raise ValueError("المهمة مش موجودة على تودوري.")
        raise ValueError(f"تودوري رد بخطأ {exc.code}.")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"مش قادر أوصل لتودوري: {exc}")


def _todoery_tasks(config) -> list:
    data = _todoery_request(config, "GET", "/api/todo/tasks?date=all")
    if isinstance(data, dict):
        tasks = data.get("tasks")
        if isinstance(tasks, list):
            return tasks
    if isinstance(data, list):
        return data
    return []


def _due_date(task: dict):
    raw = task.get("due") or task.get("date") or ""
    if not raw:
        return None
    text = str(raw)[:10].replace("/", "-")
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _format_tasks(tasks: list, heading: str) -> str:
    if not tasks:
        return heading + "\nمفيش حاجة."
    lines = [heading]
    for task in tasks[:25]:
        title = task.get("title") or "(بدون عنوان)"
        bits = []
        category = task.get("cat")
        if isinstance(category, str) and category and category != "study":
            bits.append(category)
        if task.get("time") not in (None, ""):
            bits.append(str(task["time"]))
        due = _due_date(task)
        today = datetime.date.today()
        if due and due < today:
            bits.append("متأخرة من " + due.strftime("%d/%m"))
        subs = task.get("subs") or []
        if isinstance(subs, list) and subs:
            done = sum(1 for item in subs if isinstance(item, dict) and item.get("done"))
            bits.append(f"{done}/{len(subs)} فرعية")
        suffix = (" — " + " • ".join(bits)) if bits else ""
        lines.append(f"• {title}{suffix}")
    if len(tasks) > 25:
        lines.append(f"…وفي {len(tasks) - 25} كمان")
    return "\n".join(lines)


def _open_tasks(tasks: list) -> list:
    opened = [t for t in tasks if isinstance(t, dict) and not t.get("done")]
    opened.sort(key=lambda t: (_due_date(t) or datetime.date.max, str(t.get("time") or "")))
    return opened


@tool("todoery_today", "todoery_today()", "مهام النهارده من تودوري (مع المتأخرة)")
def todoery_today(args, config) -> str:
    today = datetime.date.today()
    tasks = [t for t in _open_tasks(_todoery_tasks(config))
             if _due_date(t) is None or _due_date(t) <= today]
    return _format_tasks(tasks, "مهام النهارده:")


@tool("todoery_week", "todoery_week()", "مهام الأسبوع الجاي من تودوري")
def todoery_week(args, config) -> str:
    today = datetime.date.today()
    limit = today + datetime.timedelta(days=7)
    tasks = [t for t in _open_tasks(_todoery_tasks(config))
             if _due_date(t) is not None and today < _due_date(t) <= limit]
    return _format_tasks(tasks, "مهام الأسبوع:")


@tool("todoery_search", "todoery_search(query)", "يدور على مهمة بالاسم في تودوري")
def todoery_search(args, config) -> str:
    needle = str(args.get("query") or "").strip().lower()
    if not needle:
        return "مفيش كلمة أدور بيها."
    hits = [t for t in _todoery_tasks(config)
            if needle in str(t.get("title") or "").lower()]
    return _format_tasks(hits[:15], f"نتايج «{needle}»:")


@tool("todoery_done", "todoery_done()", "آخر المهام اللي خلصت في تودوري")
def todoery_done(args, config) -> str:
    done = [t for t in _todoery_tasks(config) if isinstance(t, dict) and t.get("done")]
    done.sort(key=lambda t: str(t.get("doneAt") or ""), reverse=True)
    return _format_tasks(done[:10], "آخر اللي خلص:")


@tool("todoery_add", "todoery_add(title, due, subs)", "يضيف مهمة جديدة في تودوري")
def todoery_add(args, config) -> str:
    title = str(args.get("title") or "").strip()
    if not title:
        return "مفيش عنوان للمهمة."
    payload = {"title": title}
    due = str(args.get("due") or "").strip()
    if due:
        payload["due"] = due[:10]
    else:
        payload["due"] = datetime.date.today().isoformat()
    category = str(args.get("cat") or "").strip()
    payload["cat"] = category or "study"
    subs = args.get("subs") or []
    if isinstance(subs, list) and subs:
        payload["subs"] = [{"title": str(item.get("title") if isinstance(item, dict) else item)}
                           for item in subs]
    data = _todoery_request(config, "POST", "/api/todo/tasks", payload)
    task = data.get("task") if isinstance(data, dict) else None
    if task:
        count = len(task.get("subs") or [])
        extra = f" و{count} خطوات فرعية" if count else ""
        return (f"ضفت «{task.get('title')}» على تودوري بتاريخ {task.get('due') or payload['due']}"
                f"{extra}.")
    return "أضفت المهمة، بس السيرفر مرجّعش تفاصيلها."


def _find_task(config, query: str) -> dict:
    needle = (query or "").strip().lower()
    tasks = [t for t in _todoery_tasks(config) if isinstance(t, dict)]
    exact = [t for t in tasks if str(t.get("title") or "").strip().lower() == needle]
    pool = exact or [t for t in tasks if needle and needle in str(t.get("title") or "").lower()]
    pool = [t for t in pool if not t.get("done")] or pool
    if not pool:
        raise ValueError(f"مفيش مهمة اسمها «{query}» في تودوري.")
    return pool[0]


@tool("todoery_complete", "todoery_complete(title)", "يعلّم مهمة في تودوري إنها خلصت")
def todoery_complete(args, config) -> str:
    query = str(args.get("title") or args.get("query") or "").strip()
    if not query:
        return "مفيش اسم مهمة."
    task = _find_task(config, query)
    fresh = _todoery_request(config, "GET", "/api/todo/tasks/" + str(task.get("id")))
    current = fresh.get("task") if isinstance(fresh, dict) else None
    if not current:
        current = task
    _todoery_request(config, "PATCH", "/api/todo/tasks/" + str(current.get("id")),
                     {"done": True})
    return f"علّمت «{current.get('title')}» خلصت."


@tool("todoery_delete", "todoery_delete(title)", "يمسح مهمة من تودوري")
def todoery_delete(args, config) -> str:
    query = str(args.get("title") or args.get("query") or "").strip()
    if not query:
        return "مفيش اسم مهمة."
    task = _find_task(config, query)
    _todoery_request(config, "DELETE", "/api/todo/tasks/" + str(task.get("id")))
    return f"مسحت «{task.get('title')}» من تودوري."


# ------------------------------------------------------------------ calendar

def _unfold(text: str) -> list:
    lines = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _parse_dt(value: str, params: dict):
    value = (value or "").strip()
    all_day = params.get("VALUE", "").upper() == "DATE" or (len(value) == 8 and "T" not in value)
    try:
        if all_day:
            return datetime.datetime.strptime(value[:8], "%Y%m%d"), True
        stamp = value.rstrip("Z")
        moment = datetime.datetime.strptime(stamp[:15], "%Y%m%dT%H%M%S")
        if value.endswith("Z"):
            moment = moment + (datetime.datetime.utcnow() - datetime.datetime.now())
        return moment, False
    except ValueError:
        return None, False


def _events(config, days: int) -> list:
    url = (config.get("calendar_ics") or "").strip()
    if not url:
        raise ValueError("مفيش لينك كالندر. افتح الإعدادات والصق «لينك كالندر» "
                         "(العنوان السري بتاع iCal من إعدادات جوجل كالندر).")
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    request = urllib.request.Request(url, headers={"User-Agent": "jarvis-desktop/1.2"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"مش قادر أقرأ الكالندر: {exc}")
    return _parse_ics(raw, days)


def _parse_ics(raw: str, days: int = 1) -> list:
    """Parse an iCal feed into the events that fall inside the next `days` days."""
    start = datetime.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + datetime.timedelta(days=days)
    found = []
    current = None
    for line in _unfold(raw):
        if line.startswith("BEGIN:VEVENT"):
            current = {"params": {}}
            continue
        if line.startswith("END:VEVENT"):
            if current and current.get("start"):
                moment = current["start"]
                if start <= moment < end:
                    found.append(current)
            current = None
            continue
        if current is None or ":" not in line:
            continue
        head, value = line.split(":", 1)
        pieces = head.split(";")
        name = pieces[0].upper()
        params = {}
        for piece in pieces[1:]:
            if "=" in piece:
                key, val = piece.split("=", 1)
                params[key.upper()] = val
        if name == "DTSTART":
            moment, all_day = _parse_dt(value, params)
            current["start"] = moment
            current["all_day"] = all_day
        elif name == "SUMMARY":
            current["title"] = value.strip()
        elif name == "LOCATION":
            current["place"] = value.strip()
        elif name == "RRULE":
            current["repeat"] = True
    found.sort(key=lambda item: item["start"])
    return found


def _format_events(events: list, heading: str) -> str:
    if not events:
        return heading + "\nمفيش مواعيد."
    lines = [heading]
    for event in events[:20]:
        title = event.get("title") or "(بدون عنوان)"
        if event.get("all_day"):
            when = "طول اليوم"
        else:
            when = event["start"].strftime("%I:%M %p").replace("AM", "ص").replace("PM", "م")
            when = event["start"].strftime("%d/%m ") + when
        bits = [when]
        if event.get("place"):
            bits.append(event["place"])
        if event.get("repeat"):
            bits.append("متكرر")
        lines.append(f"• {title} — " + " • ".join(bits))
    return chr(10).join(lines)


@tool("calendar_today", "calendar_today()", "مواعيد النهارده من جوجل كالندر")
def calendar_today(args, config) -> str:
    return _format_events(_events(config, 1), "مواعيد النهارده:")


@tool("calendar_week", "calendar_week()", "مواعيد الأسبوع من جوجل كالندر")
def calendar_week(args, config) -> str:
    return _format_events(_events(config, 8), "مواعيد الأسبوع:")


# ------------------------------------------------------------------ telegram

def telegram_send_text(token: str, chat_id: str, text: str) -> str:
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:3900]}).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=data, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read().decode("utf-8", "replace")


@tool("send_telegram", "send_telegram(text)", "يبعت رسالة على تليجرام للموبايل")
def send_telegram(args, config) -> str:
    token = (config.get("telegram_token") or "").strip()
    chat_id = str(config.get("telegram_chat_id") or "").strip()
    if not token or not chat_id:
        return "تليجرام مش مربوط. حط التوكن في الإعدادات وابعتله رسالة أول مرة."
    text = str(args.get("text") or "").strip()
    if not text:
        return "مفيش نص أبعته."
    try:
        telegram_send_text(token, chat_id, text)
        return "بعتّها على تليجرام."
    except Exception as exc:
        return f"مقدرتش أبعت على تليجرام: {exc}"


# -------------------------------------------------------------------- email

@tool("gmail_inbox", "gmail_inbox(count)", "آخر رسايل الإنبوكس (قراءة بس)")
def gmail_inbox_tool(args, config) -> str:
    import mail
    try:
        return mail.format_list(mail.inbox(config, int(args.get("count") or 8)), "آخر الميل:")
    except mail.MailError as exc:
        return str(exc)
    except Exception as exc:
        return f"مقدرتش أقرا الميل: {exc}"


@tool("gmail_unseen", "gmail_unseen(count)", "الرسايل اللي لسه متقرتش (قراءة بس)")
def gmail_unseen_tool(args, config) -> str:
    import mail
    try:
        return mail.format_list(mail.unseen(config, int(args.get("count") or 8)),
                                "الميل اللي متقراش:")
    except mail.MailError as exc:
        return str(exc)
    except Exception as exc:
        return f"مقدرتش أقرا الميل: {exc}"


@tool("gmail_search", "gmail_search(query)", "يدور في الميل بالمرسل أو الموضوع")
def gmail_search_tool(args, config) -> str:
    import mail
    query = str(args.get("query") or "").strip()
    try:
        return mail.format_list(mail.search(config, query, int(args.get("count") or 8)),
                                f"نتايج الميل عن «{query}»:")
    except mail.MailError as exc:
        return str(exc)
    except Exception as exc:
        return f"مقدرتش أدور في الميل: {exc}"


@tool("gmail_read", "gmail_read(id)", "يفتح رسالة ويقرا نصها")
def gmail_read_tool(args, config) -> str:
    import mail
    ident = str(args.get("id") or "").strip()
    if not ident:
        return "محتاج رقم الرسالة اللي ظهر في القايمة."
    try:
        message = mail.read_message(config, ident)
    except mail.MailError as exc:
        return str(exc)
    except Exception as exc:
        return f"مقدرتش أقرا الرسالة: {exc}"
    return (f"من: {message['from']}\nالتاريخ: {message['date']}\n"
            f"الموضوع: {message['subject']}\n\n{message['body'][:2500]}")


# ------------------------------------------------------------------ assistant

@tool("device_status", "device_status()", "المعالج والرام والقرص والكارت")
def device_status_tool(args, config) -> str:
    import assistant
    return assistant.device_status()


@tool("read_table", "read_table(path)", "يقرا ملف Excel أو CSV ويلخص صفوفه")
def read_table_tool(args, config) -> str:
    import assistant
    return assistant.read_table(str(args.get("path") or ""))


@tool("search_in_files", "search_in_files(folder, text)", "يدور على كلمة جوه ملفات فولدر")
def search_in_files_tool(args, config) -> str:
    import assistant
    return assistant.search_in_files(str(args.get("folder") or ""), str(args.get("text") or ""))


@tool("diagnose", "diagnose()", "يفحص جارفيس نفسه ويقول إيه اللي محتاج تظبيط")
def diagnose_tool(args, config) -> str:
    import assistant
    return assistant.diagnose(config)


@tool("clipboard_history", "clipboard_history(query)", "يدور في اللي اتنسخ قبل كده")
def clipboard_history_tool(args, config) -> str:
    import assistant
    return assistant.clipboard_history(str(args.get("query") or ""))


@tool("smart_search", "smart_search(query, folder)", "بحث واحد في اللابتوب والنت مع بعض")
def smart_search_tool(args, config) -> str:
    import assistant
    return assistant.smart_search(str(args.get("query") or args.get("text") or ""),
                                  str(args.get("folder") or ""))


@tool("open_apps", "open_apps()", "البرامج المفتوحة دلوقتي واللي قدامك")
def open_apps_tool(args, config) -> str:
    import assistant
    return assistant.open_apps()


@tool("write_doc", "write_doc(title, lines)", "يعمل ملف وورد (docx) من عنوان وسطور")
def write_doc_tool(args, config) -> str:
    import assistant
    lines = args.get("lines") or args.get("content") or []
    if isinstance(lines, str):
        lines = lines.split("\n")
    return assistant.make_docx(str(args.get("title") or "مستند"), lines,
                               str(args.get("path") or ""))


@tool("command_center", "command_center()", "حالة الجهاز والبرامج والخدمات وآخر الشغل")
def command_center_tool(args, config) -> str:
    import assistant
    return assistant.command_center(config)


@tool("make_report", "make_report(title, lines)", "يعمل تقرير PDF على الديسكتوب")
def make_report_tool(args, config) -> str:
    import assistant
    lines = args.get("lines") or []
    if isinstance(lines, str):
        lines = lines.split("\n")
    return assistant.make_report(str(args.get("title") or "تقرير"), lines,
                                 str(args.get("path") or ""))


@tool("make_csv", "make_csv(rows)", "يعمل ملف CSV/Excel من صفوف")
def make_csv_tool(args, config) -> str:
    import assistant
    rows = args.get("rows") or []
    return assistant.make_csv(rows, str(args.get("path") or ""))


@tool("briefing", "briefing()", "ملخص الصباح: مواعيد النهارده ومهامه")
def briefing_tool(args, config) -> str:
    import assistant
    return assistant.morning_briefing(config)


# ---------------------------------------------------------------- browsing

@tool("web_search", "web_search(query)", "يدور على النت ويرجّع أول النتايج باللينكات")
def web_search(args, config) -> str:
    import browsing
    return browsing.search_text(str(args.get("query") or ""), int(args.get("count") or 5))


@tool("read_page", "read_page(url)", "يفتح صفحة ويب ويقرأ نصها")
def read_page(args, config) -> str:
    import browsing
    url = str(args.get("url") or "").strip()
    if not url.startswith("http"):
        return "محتاج لينك كامل يبدأ بـ http."
    try:
        raw = browsing._fetch(url)
    except Exception as exc:
        return f"مقدرتش أفتح الصفحة: {exc}"
    text = browsing.strip_html(raw, int(args.get("limit") or 3000))
    return text or "(الصفحة مفيهاش نص مقروء)"


@tool("open_web", "open_web(target)", "يفتح المتصفح على لينك أو على نتيجة بحث")
def open_web(args, config) -> str:
    import browsing
    import tools as toolmod
    target = str(args.get("target") or args.get("url") or args.get("query") or "").strip()
    if not target:
        return "مفيش حاجة أفتحها."
    if target.startswith("http"):
        return toolmod.open_url(target)
    results = browsing.web_search(target, 5)
    toolmod.open_url("https://duckduckgo.com/?q=" + urllib.parse.quote(target))
    if not results:
        return f"فتحت المتصفح على بحث «{target}» بس مفيش نتايج أقراها."
    return "فتحت المتصفح على البحث، ودي النتايج:\n" + browsing.search_text(target, 5)


@tool("youtube_search", "youtube_search(query)", "يدور على يوتيوب ويرجّع الفيديوهات باللينكات")
def youtube_search_tool(args, config) -> str:
    import browsing
    return browsing.youtube_text(str(args.get("query") or ""), int(args.get("count") or 5))


@tool("youtube_open", "youtube_open(query)", "يدور على يوتيوب ويفتح الفيديو الأول")
def youtube_open(args, config) -> str:
    import browsing
    import tools as toolmod
    query = str(args.get("query") or "").strip()
    if not query:
        return "مفيش كلمة أدور بيها على يوتيوب."
    videos = browsing.youtube_search(query, 5)
    if not videos:
        toolmod.open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote(query))
        return f"مفيش فيديو اتلقى عن «{query}»، ففتحت صفحة البحث على يوتيوب."
    top = videos[0]
    toolmod.open_url(top["url"])
    lines = [f"فتحت: {top['title']} — {top.get('channel') or ''}".strip(),
             top["url"]]
    if len(videos) > 1:
        lines.append("وفيه كمان:")
        for video in videos[1:4]:
            lines.append(f"• {video['title']} — {video['url']}")
    return chr(10).join(lines)


@tool("spotify_play", "spotify_play(query)", "يشغّل أغنية أو قايمة على سبوتيفاي")
def spotify_play_tool(args, config) -> str:
    import assistant
    return assistant.spotify_play(str(args.get("query") or ""))


@tool("who_am_i", "who_am_i()", "يعرض التاريخ والوقت وحالة الجهاز")
def who_am_i(args, config) -> str:
    import tools as toolmod
    return toolmod.system_info()
