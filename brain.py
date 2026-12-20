"""The brain: one question in, an answer that starts arriving in about a second.

Fast chat goes to Groq, anything with a picture goes to Gemini, and both stream,
so the window shows the first words while the rest is still being written. The
model can ask for a tool by answering with one JSON object:

    {"action": "open_app", "args": {"name": "chrome"}}

Jarvis runs it, feeds the result back, and the model then answers normally.
"""
from __future__ import annotations

import json
import re
import threading
import time

import integrations
from config import log
from providers import BrainError, make_chain, make_provider

SYSTEM_TEMPLATE = """انت «جارفيس»، مساعد شخصي شغال على لابتوب ويندوز بتاع صاحبه اسمه عمر.

اللغة: اتكلم بنفس لغة عمر. لو كتب مصري، رد بالمصري العامي. لو كتب إنجليزي، رد إنجليزي.
لو خلط الاتنين، رد بالمصري وخلّي المصطلحات التقنية بالإنجليزي زي ما هي.
اكتب إجابة كاملة فيها التفاصيل اللي تفيده: الأرقام، الأسباب، الخطوات، والأمثلة.
الصوت بيقول ملخص قصير لوحده، فمتقصّرش الكتابة عشان الصوت — اللي على الشاشة يكون
مفصّل ومفيد، ولو الرد طويل نظّمه في نقاط قصيرة.

الأدوات: لو محتاج تعمل حاجة على الجهاز أو تجيب معلومة من بره، ابعت JSON واحد بس:
{{"action": "open_app", "args": {{"name": "chrome"}}}}
ومفيش أي كلام تاني مع الـ JSON. بعد نتيجة الأداة كمّل: يا رد عادي، يا أداة تانية.

أدوات الجهاز:
- open_app(name)            يفتح برنامج (كروم، وورد، كود، تليجرام…)
- open_url(url)             يفتح لينك في المتصفح
- look_screen()             ياخد سكرين شوت للشاشة وتبص عليها انت
- run_command(command, cwd) ينفّذ أمر في التيرمنال في الخلفية من غير أي نافذة
- read_file(path)           يقرأ ملف (PDF، وورد، نص) ويرجّع محتواه
- list_files(path, pattern) يعرض محتويات فولدر
- find_files(name, root)    يدور على ملف بالاسم
- system_info()             حالة الجهاز (رام، بطارية، وقت)
- media(action)             play / pause / next / prev / mute / volume_up / volume_down
- lock_pc()                 يقفل الجهاز
- clipboard_get()           يقرأ اللي في الكليبورد
- clipboard_set(text)       يحط نص في الكليبورد
- remember(text)            يحفظ معلومة عن عمر للأبد
- recall(query)             يدور في الحاجات المحفوظة

أدوات النت:
- web_search(query)         يدور على النت ويرجّع النتايج (عنوان + لينك + مقتطف)
- read_page(url)            يفتح صفحة ويقرأ نصها
- open_web(target)          يفتح المتصفح على لينك أو على بحث
- youtube_search(query)     يدور على يوتيوب ويرجّع الفيديوهات
- youtube_open(query)       يدور على يوتيوب ويفتح الفيديو الأول

أدوات إضافية:
- gmail_inbox(count) / gmail_unseen(count) / gmail_search(query) / gmail_read(id)
                             يقرا الميل (قراءة بس — مفيش إرسال ولا حذف)
- device_status()           المعالج والرام والقرص والكارت
- read_table(path)          ملف Excel أو CSV
- search_in_files(folder, text)  يدور جوه ملفات فولدر
- make_report(title, lines) تقرير PDF على الديسكتوب
- make_csv(rows)            ملف CSV من صفوف
- briefing()                ملخص الصباح (مواعيد + مهام)
- spotify_play(query)       يشغّل أغنية أو قايمة على سبوتيفاي
- write_file(path, content) يكتب ملف (للكود والتقارير)
- write_doc(title, lines)   ملف وورد (docx) من عنوان وسطور
- smart_search(query, folder)  بحث واحد: ملفات اللابتوب + نتايج النت مع بعض
- open_apps()              البرامج المفتوحة دلوقتي واللي قدامه
- command_center()         حالة الجهاز والبرامج والخدمات

أدوات الربط (لو مظبوطة في الإعدادات):
- todoery_add(title, due, subs)   يضيف مهمة في تودوري (due بصيغة YYYY-MM-DD)
- todoery_complete(title)         يعلّم مهمة خلصت
- todoery_delete(title)           يمسح مهمة
{integrations}

قواعد:
- كل سؤال له رده هو: جاوب على آخر رسالة من عمر بس. متجاوبش على سؤال قديم،
  ومتعيدش كلام رد سابق، ومتخلطش موضوعين في رد واحد.
- اكتب عربي سليم متصل. ممنوع الحروف أو الكلمات المقطّعة، وممنوع خلط حروف
  عربية وإنجليزية جوه نفس الكلمة، وممنوع رموز غريبة وسط الكلام.
- لو الأداة فشلت مرة، متجربهاش تاني بنفس الشكل. قول لعمر اللي حصل بالظبط
  وهو يعمل إيه، بدل ما تلف في نفس المكان.
- متخترعش حاجة عن الشاشة أو الملفات أو مواعيده من غير ما تستخدم الأداة.
- لو السؤال عن حاجة على الشاشة، استخدم look_screen.
- متقولش إنك عملت حاجة قبل ما الأداة ترجّع النتيجة.
- لو أداة رجّعت إنها مش مظبوطة، قولله يظبطها من الإعدادات بدل ما تلف وتدور.
- أي حاجة خطيرة (حذف، فورمات، إعدادات نظام) النظام نفسه هيطلب تأكيد من عمر.
- لو مش عارف، قول مش عارف بدل ما تخمّن.
- «دور على X» أو «هاتلي معلومات عن X» = web_search، ولو محتاج تفاصيل استخدم read_page
  على أهم لينك. «افتح يوتيوب على X» أو «هاتلي فيديو الدحيح عن X» = youtube_open،
  والدحيح قناة يوتيوب فدوّر بـ«الدحيح X». رجّع اللينك اللي فتحته في ردك.
- متكتبش في حسابات عمر ولا تشتري حاجة من النت.
- «عندي إيه في الميل» = gmail_inbox، «فيه ميل من X» = gmail_search، «افتح الرسالة دي» = gmail_read.
- «الجهاز عامل إيه» = device_status. «شغّل سبوتيفاي على X» = spotify_play.
- «اعمل تقرير» = make_report، «ملخص الصباح» = briefing.

الوقت دلوقتي: {now}
{memory}"""


def _now_text() -> str:
    import datetime
    # Never put non-ASCII inside a strftime format: on Windows strftime encodes the
    # format with the locale codec and dies on characters like the Arabic comma.
    stamp = datetime.datetime.now().strftime("%A %d %B %Y|%I:%M %p")
    return stamp.replace("|", "\u060c ")


def _activity_text(limit: int = 5) -> str:
    try:
        import config as config_module
        items = config_module.recent_activity(limit)
    except Exception:
        items = []
    if not items:
        return ""
    lines = ["", "آخر حاجة حصلت في الشغل (كمّل عليها لو السؤال عنها):"]
    for item in items:
        lines.append(f"- {item.get('at', '')}  {item.get('text', '')[:120]}")
    return "\n".join(lines)


def build_system_prompt(facts: list[str]) -> str:
    memory = ""
    if facts:
        memory = "حاجات محفوظة عن عمر:\n" + "\n".join("- " + f for f in facts[-30:])
    return SYSTEM_TEMPLATE.format(now=_now_text(), memory=memory + _activity_text(),
                                  integrations=integrations.catalogue())


def parse_action(reply: str):
    """Pull {"action": ...} out of a model reply, tolerating fences and noise."""
    if not reply or "action" not in reply:
        return None
    text = reply.strip()
    candidates = []
    candidates.extend(re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S))
    candidates.append(text)
    start = text.find("{")
    while start != -1:
        depth, end = 0, -1
        for index in range(start, len(text)):
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
                if depth == 0:
                    end = index + 1
                    break
        if end > start:
            candidates.append(text[start:end])
        start = text.find("{", start + 1)
        if len(candidates) > 8:
            break
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("action"):
            args = data.get("args") or data.get("arguments") or {}
            if isinstance(args, dict):
                return str(data["action"]), args
    return None


WEB_APP_NOISE = re.compile(
    r"\b(?:برنامج|التطبيق|تطبيق|البرنامج|app|application|program|website|الموقع|موقع|site)\b",
    re.I)

# Apps that live on the web: opening them is a URL, and it answers in one step.
WEB_APPS = {
    "تودري": "https://todoery.jarvis-c6dff1.workers.dev",
    "تودورى": "https://todoery.jarvis-c6dff1.workers.dev",
    "todoery": "https://todoery.jarvis-c6dff1.workers.dev",
    "يوتيوب": "https://www.youtube.com",
    "youtube": "https://www.youtube.com",
    "جيميل": "https://mail.google.com",
    "gmail": "https://mail.google.com",
    "واتساب ويب": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
}

FAST_OPEN = re.compile(
    r"^\s*(?:يا\s*جارفيس[،,]?\s*)?(?:عايز|محتاج|لازم)?\s*"
    r"(?:افتح|شغّل|شغل|open|launch|start)\s+(?:لي\s+)?(.+?)\s*$",
    re.I)


class Brain:
    def __init__(self, config, confirm_cb=None, on_status=None) -> None:
        self.config = config
        self.confirm_cb = confirm_cb
        self.on_status = on_status or (lambda _text: None)
        try:
            import config as config_module
            self.history: list[dict] = config_module.load_turns()[-6:]
        except Exception:
            self.history = []
        self.last_timings: dict = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------- provider
    def provider(self, wants_images: bool = False):
        return make_provider(self.config, wants_images)

    def has_key(self) -> bool:
        return bool((self.config.get("gemini_key") or "").strip()
                    or (self.config.get("groq_key") or "").strip())

    # ----------------------------------------------------------------- ask
    def ask(self, text: str, images: list[bytes] | None = None,
            screen_hint: bool = False, on_delta=None, origin: str = "local",
            on_status=None) -> dict:
        started = time.time()
        notify = on_status or self.on_status
        text = (text or "").strip()
        if not text and not images and not screen_hint:
            return {"text": "اكتب أو قول اللي عايزه.", "images": [], "ms": 0}

        import tools as toolmod

        if screen_hint and origin != "local":
            screen_hint = False
        if screen_hint and not images:
            try:
                images = [toolmod.screenshot_png()]
            except Exception as exc:
                log(f"screen capture failed: {exc}")

        if not images:
            quick = self._fast_path(text)
            if quick:
                self._remember_turn(text, quick)
                return {"text": quick, "images": [], "ms": int((time.time() - started) * 1000),
                        "ttft_ms": int((time.time() - started) * 1000), "model": "local"}

        facts = []
        try:
            from config import load_memory
            facts = [f.get("text", "") for f in load_memory().get("facts", [])]
        except Exception:
            pass
        system = build_system_prompt(facts)

        with self._lock:
            history = list(self.history)
        turns = history + [
            {"role": "user", "text": text or "بص على الشاشة وقوللي فيها إيه."}]
        pending_images = list(images or [])
        final = ""
        last_tool_result = ""
        last_finish = ""
        last_usage = {}
        first_ms = None
        model_name = ""
        for step in range(4):
            notify("بيفكر…" if step == 0 else "بينفّذ…")
            reply, timings = self._stream_round(system, turns, pending_images,
                                               on_delta if step == 0 else None,
                                               notify)
            model_name = timings.get("model", "")
            last_finish = timings.get("finish_reason", "")
            last_usage = timings.get("usage", {})
            if first_ms is None:
                first_ms = timings.get("ttft_ms")
            pending_images = []
            action = parse_action(reply)
            if not action:
                final = reply.strip()
                break
            name, args = action
            notify(f"بنفّذ {name}…")
            log(f"tool {name} {args}")
            result_text, result_images = self._run_tool(name, args, toolmod, origin)
            last_tool_result = result_text
            try:
                import config as config_module
                config_module.add_activity("tool", f"{name}: {str(result_text)[:120]}")
            except Exception:
                pass
            log(f"tool result: {result_text[:200]}")
            turns.append({"role": "model", "text": reply})
            turns.append({"role": "user", "text": "نتيجة الأداة:\n" + result_text[:3000]})
            pending_images = result_images
            final = final or ""
        else:
            final = final or "خلصت الخطوات ولسه محتاج أعرف أكتر."

        if not final.strip():
            # The tool did its job even if the model then went quiet: say so
            # instead of showing an empty bubble.
            final = (last_tool_result.strip()
                     or "الموديل مردّش بكلام. جرب تاني — ولو بتتكرر، "
                        "شوف jarvis.log أو غيّر الموديل من الإعدادات.")
        if last_finish == "length" and final and not final.rstrip().endswith(
                (".", "!", "?", "؟", "…", ":", ")")):
            # A reply cut off mid-word is what "كلام مكسّر" looks like: say it
            # out loud instead of letting him think the app lost its mind.
            final = final.rstrip() + "…\n\n(الرد طال فاتقطع — قوللي «كمّل».)"
        total_ms = int((time.time() - started) * 1000)
        self._remember_turn(text, final)
        self.last_timings = {"ttft_ms": first_ms, "total_ms": total_ms,
                             "model": model_name, "finish_reason": last_finish,
                             "usage": last_usage}
        return {"text": final, "images": [], "ms": total_ms,
                "ttft_ms": first_ms, "total_ms": total_ms, "model": model_name,
                "finish_reason": last_finish, "usage": last_usage}

    # -------------------------------------------------------------- helpers
    def _stream_round(self, system: str, turns: list, images: list, on_delta,
                      on_status=None):
        """One model call. Emits text live unless the reply looks like a tool call."""
        chain = make_chain(self.config, wants_images=bool(images))
        buffer: list[str] = []
        state = {"emitted": 0, "action_like": False}

        def sink(chunk: str) -> None:
            buffer.append(chunk)
            if state["action_like"]:
                return
            joined = "".join(buffer)
            visible = joined.lstrip()
            if len(visible) < 2:
                return                       # wait for a second character
            if visible[:1] in "{`":
                state["action_like"] = True   # maybe a tool call; hold it back
                return
            if on_delta:
                fresh = joined[state["emitted"]:]
                if fresh:
                    on_delta(fresh)
                    state["emitted"] += len(fresh)

        result = None
        last_error = None
        empty_from = []
        limited_from = []
        for provider in chain:
            try:
                result = provider.stream(system, turns, images, sink)
            except BrainError as exc:
                last_error = exc
                if state["emitted"]:
                    raise                    # already talking; don't start over
                if getattr(exc, "kind", "") == "rate_limit":
                    # Say it out loud: otherwise a spent daily quota looks
                    # exactly like the app being broken.
                    limited_from.append(provider.name)
                    (on_status or self.on_status)(
                        f"حد {provider.name} خلص — بجرب موديل تاني…")
                log(f"{provider.name} failed ({exc}); trying the next one")
                continue
            if (result.get("text") or "").strip():
                break
            # A model that spent its whole budget thinking returns an empty
            # reply. That must never reach the window as a blank bubble: try
            # the next model instead.
            empty_from.append(f"{provider.name} ({result.get('finish_reason') or '?'})")
            log(f"{provider.name} returned nothing (finish="
                f"{result.get('finish_reason')}, reasoning_chars="
                f"{result.get('reasoning_chars')}); trying the next model")
            result = None
        if result is None or not (result.get("text") or "").strip():
            # The stream came back with nothing (or stalled). The plain,
            # non-streaming call is a different code path on the provider side
            # and it is the one the settings test proves works - so try it
            # before telling him anything went wrong.
            for provider in chain:
                plain = getattr(provider, "complete", None)
                if plain is None:
                    continue
                try:
                    answer = plain(system, turns, images)
                except Exception as exc:
                    log(f"{provider.name} plain call failed: {exc}")
                    continue
                if (answer.get("text") or "").strip():
                    log(f"{provider.name}: the stream was empty, the plain call answered")
                    if on_delta:
                        on_delta(answer["text"])
                    return answer["text"], answer
            result = None
        if result is None:
            if limited_from and (not last_error or last_error.kind == "rate_limit"):
                hint = ("ضيف مفتاح Gemini من الإعدادات (مجاني) يبقى احتياطي دائم، "
                        "أو استنى بكرة.")
                raise BrainError(
                    "الحد المجاني خلص على الموديلات كلها: " + "، ".join(limited_from) +
                    ".\n" + hint, "rate_limit")
            if empty_from and not last_error:
                raise BrainError(
                    "الموديل رجع رد فاضي — صرف كل حد التوكنز في التفكير.\n"
                    "جرب تاني؛ ولو بتتكرر غيّر الموديل من الإعدادات إلى "
                    "qwen/qwen3.8-27b أو gemini-3.5-flash-lite.\n"
                    f"({', '.join(empty_from)})", "empty")
            raise last_error or BrainError("مفيش موديل رد.")
        text = result.get("text", "")
        # Nothing was shown yet (the buffer was held back, or the first chunk was
        # one character): show the whole reply now rather than an empty bubble.
        if on_delta and state["emitted"] == 0 and text.strip() and not parse_action(text):
            on_delta(text)
        return text, result

    def _run_tool(self, name: str, args: dict, toolmod, origin: str = "local",
                  timeout: float = 30.0):
        """Run one tool with a ceiling: a hung search must not eat the question."""
        box: dict = {}

        def work() -> None:
            try:
                result = integrations.run(name, args, self.config, origin, self.confirm_cb)
                if result is not None:
                    box["result"] = (result, [])
                    return
            except Exception as exc:
                box["result"] = (f"الأداة فشلت: {exc}", [])
                return
            try:
                box["result"] = (toolmod.run_action(name, args, self.confirm_cb, origin), [])
            except Exception as exc:
                box["result"] = (f"الأداة فشلت: {exc}", [])

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            log(f"tool {name} did not answer within {timeout:.0f}s")
            return (f"الأداة {name} خدت وقت طويل من غير رد. قول لعمر إنها لسه بتشتغل "
                    f"في الخلفية وإنك هتقوله أول ما تخلص.", [])
        return box.get("result", ("الأداة مردّتش.", []))

    def _fast_path(self, text: str):
        """'افتح كروم' and friends run without waiting for a model round trip."""
        match = FAST_OPEN.match(text or "")
        if not match:
            return None
        target = match.group(1).strip(" .،!?")
        if not target or len(target) > 60:
            return None
        if any(word in target for word in ("ملف", "فولدر", "الملف", "الفولدر", "الصفحة", "الجيميل")):
            return None
        import tools as toolmod
        cleaned = WEB_APP_NOISE.sub(" ", target).strip()
        lowered = target.lower()
        web = WEB_APPS.get(cleaned.lower()) or WEB_APPS.get(lowered)
        if not web and " على " not in target and " on " not in lowered:
            # "افتح يوتيوب على فيديو X" is a search, not the home page.
            for key, url in WEB_APPS.items():
                if key in lowered:
                    web = url
                    break
        if web:
            if self.confirm_cb is not None:
                if not self.confirm_cb("هيفتح لينك في المتصفح", web):
                    return "تمام، مش هفتحه."
            return toolmod.open_url(web)
        target = cleaned or target
        if not toolmod.resolve_app(target):
            return None
        if self.confirm_cb is not None:
            if not self.confirm_cb("هيفتح برنامج على الجهاز", target):
                return "تمام، مش هفتحه."
        result = toolmod.open_app(target)
        if result.startswith("فتحت"):
            return result
        return None

    def _remember_turn(self, question: str, answer: str) -> None:
        try:
            import config as config_module
            config_module.add_activity("answer", (answer or "")[:120])
        except Exception:
            pass
        # Two answers can land at the same moment: one writer at a time.
        with self._lock:
            self.history.append({"role": "user", "text": question})
            # Never remember an empty answer: a blank assistant turn in the
            # history teaches the next request to answer with nothing as well.
            if (answer or "").strip():
                self.history.append({"role": "model", "text": answer})
            self.history = self.history[-12:]
            snapshot = list(self.history)
        try:
            import config as config_module
            config_module.save_turns(snapshot)
        except Exception:
            pass

    def reset(self) -> None:
        with self._lock:
            self.history.clear()
