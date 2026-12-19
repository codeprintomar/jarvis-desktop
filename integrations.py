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


def run(name: str, args: dict, config):
    entry = REGISTRY.get(name)
    if entry is None:
        return None
    return entry["fn"](args or {}, config)


def _get_json(url: str, headers: dict) -> dict:
    request = urllib.request.Request(url, headers={
        "Accept": "application/json", "User-Agent": "jarvis-desktop/1.2", **headers})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


# ------------------------------------------------------------------- todoery

def _todoery_state(config) -> dict:
    key = (config.get("todoery_key") or "").strip()
    if not key:
        raise ValueError("مفيش مفتاح ربط لتودوري. افتح الإعدادات والصق «مفتاح تودوري».")
    base = (config.get("todoery_base") or TODOERY_BASE).strip().rstrip("/")
    try:
        return _get_json(base + "/api/todo/state", {"Authorization": "Bearer " + key})
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise ValueError("مفتاح تودوري مرفوض. اتأكد إنه صح من الإعدادات.")
        raise ValueError(f"سيرفر تودوري رد بخطأ {exc.code}.")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ValueError(f"مش قادر أوصل لتودوري: {exc}")


def _due_date(task: dict):
    raw = task.get("due") or task.get("date") or ""
    if not raw:
        return None
    text = str(raw)[:10].replace("/", "-")
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _category_names(state: dict) -> dict:
    names = {}
    for item in state.get("cats") or []:
        if isinstance(item, dict) and item.get("id"):
            names[item["id"]] = item.get("name") or ""
    return names


def _format_tasks(state: dict, tasks: list, heading: str) -> str:
    cats = _category_names(state)
    if not tasks:
        return heading + "\nمفيش حاجة."
    lines = [heading]
    for task in tasks[:25]:
        title = task.get("title") or "(بدون عنوان)"
        bits = []
        category = cats.get(task.get("cat")) if task.get("cat") else ""
        if category:
            bits.append(category)
        if task.get("time"):
            bits.append(str(task["time"]))
        due = _due_date(task)
        today = datetime.date.today()
        if due and due < today:
            bits.append("متأخرة من " + due.strftime("%d/%m"))
        subs = task.get("subs") or []
        if isinstance(subs, list) and subs:
            done = sum(1 for s in subs if isinstance(s, dict) and s.get("done"))
            bits.append(f"{done}/{len(subs)} فرعية")
        suffix = (" — " + " • ".join(bits)) if bits else ""
        lines.append(f"• {title}{suffix}")
    if len(tasks) > 25:
        lines.append(f"…وفي {len(tasks) - 25} كمان")
    return chr(10).join(lines)


def _open_tasks(state: dict) -> list:
    tasks = [t for t in (state.get("tasks") or [])
             if isinstance(t, dict) and not t.get("done")]
    tasks.sort(key=lambda t: (_due_date(t) or datetime.date.max, str(t.get("time") or "")))
    return tasks


@tool("todoery_today", "todoery_today()", "مهام النهارده من تودوري (مع المتأخرة)")
def todoery_today(args, config) -> str:
    state = _todoery_state(config)
    today = datetime.date.today()
    tasks = [t for t in _open_tasks(state)
             if (_due_date(t) is None or _due_date(t) <= today)]
    return _format_tasks(state, tasks, "مهام النهارده:")


@tool("todoery_week", "todoery_week()", "مهام الأسبوع الجاي من تودوري")
def todoery_week(args, config) -> str:
    state = _todoery_state(config)
    today = datetime.date.today()
    limit = today + datetime.timedelta(days=7)
    tasks = [t for t in _open_tasks(state)
             if _due_date(t) is not None and today < _due_date(t) <= limit]
    return _format_tasks(state, tasks, "مهام الأسبوع:")


@tool("todoery_search", "todoery_search(query)", "يدور على مهمة بالاسم في تودوري")
def todoery_search(args, config) -> str:
    needle = str(args.get("query") or "").strip().lower()
    if not needle:
        return "مفيش كلمة أدور بيها."
    state = _todoery_state(config)
    hits = [t for t in (state.get("tasks") or [])
            if isinstance(t, dict) and needle in str(t.get("title") or "").lower()]
    return _format_tasks(state, hits[:15], f"نتايج «{needle}»:")


@tool("todoery_done", "todoery_done()", "آخر المهام اللي خلصت في تودوري")
def todoery_done(args, config) -> str:
    state = _todoery_state(config)
    done = [t for t in (state.get("tasks") or []) if isinstance(t, dict) and t.get("done")]
    done.sort(key=lambda t: str(t.get("doneAt") or ""), reverse=True)
    return _format_tasks(state, done[:10], "آخر اللي خلص:")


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
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text[:3900]}).encode()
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


@tool("who_am_i", "who_am_i()", "يعرض التاريخ والوقت وحالة الجهاز")
def who_am_i(args, config) -> str:
    import tools as toolmod
    return toolmod.system_info()
