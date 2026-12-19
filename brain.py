"""The brain: one question in, one answer out, with a few tool calls in between.

Two free providers are supported, both without a bank card:
  * Google Gemini  - free tier, understands Arabic/English mixed and sees images
  * Groq           - free tier, very fast text and vision
The model may ask Jarvis to use a tool by answering with a single JSON object:
    {"action": "open_app", "args": {"name": "chrome"}}
Jarvis runs it, feeds the result back, and the model then answers normally.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request

from config import log

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class BrainError(Exception):
    """Something the owner can act on: a missing key, a network problem."""


# ------------------------------------------------------------------ providers

class GeminiProvider:
    name = "Gemini"

    def __init__(self, key: str, model: str) -> None:
        self.key = key
        self.model = model

    def complete(self, system: str, turns: list, images: list[bytes]) -> str:
        contents = []
        for turn in turns:
            role = "user" if turn["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": turn["text"]}]})
        if images:
            parts = [{"text": "(دي صورة الشاشة/الملف الحالي)"}]
            for png in images[:4]:
                parts.append({"inline_data": {
                    "mime_type": "image/png",
                    "data": base64.b64encode(png).decode("ascii")}})
            contents.append({"role": "user", "parts": parts})
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.35, "maxOutputTokens": 1024},
        }
        data = _post_json(GEMINI_URL.format(model=self.model, key=self.key), payload,
                          headers={})
        try:
            candidates = data.get("candidates") or []
            parts = candidates[0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts).strip()
        except (IndexError, KeyError, TypeError):
            reason = ""
            try:
                reason = data["promptFeedback"]["blockReason"]
            except (KeyError, TypeError):
                pass
            raise BrainError("الموديل مردّش بحاجة." + (f" (سبب: {reason})" if reason else ""))


class GroqProvider:
    name = "Groq"

    def __init__(self, key: str, text_model: str, vision_model: str) -> None:
        self.key = key
        self.text_model = text_model
        self.vision_model = vision_model

    def complete(self, system: str, turns: list, images: list[bytes]) -> str:
        messages = [{"role": "system", "content": system}]
        for turn in turns:
            messages.append({"role": "user" if turn["role"] == "user" else "assistant",
                             "content": turn["text"]})
        if images:
            content = [{"type": "text", "text": "(دي صورة الشاشة/الملف الحالي)"}]
            for png in images[:3]:
                encoded = base64.b64encode(png).decode("ascii")
                content.append({"type": "image_url",
                                "image_url": {"url": "data:image/png;base64," + encoded}})
            messages.append({"role": "user", "content": content})
        model = self.vision_model if images else self.text_model
        payload = {"model": model, "messages": messages,
                   "temperature": 0.35, "max_tokens": 1024}
        data = _post_json(GROQ_URL, payload,
                          headers={"Authorization": f"Bearer {self.key}"})
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError):
            raise BrainError("Groq مردّش بحاجة.")


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 60,
               retries: int = 1) -> dict:
    body = json.dumps(payload).encode("utf-8")
    last_error = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json", "User-Agent": "jarvis-desktop/1.0",
            **headers})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            last_error = f"HTTP {exc.code}: {detail}"
            if exc.code in (429, 500, 502, 503) and attempt < retries:
                time.sleep(1.5)
                continue
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt < retries:
                time.sleep(1.0)
                continue
            break
    raise BrainError(_friendly_error(last_error or "مشكلة شبكة"))


def _friendly_error(detail: str) -> str:
    low = detail.lower()
    if "no longer available" in low or ("404" in low and "model" in low) or "not found" in low:
        return ("الموديل اللي في الإعدادات مش متاح لحسابك دلوقتي.\n"
                "افتح الإعدادات وغيّر «موديل Gemini» إلى: gemini-3.5-flash-lite\n"
                f"({detail[:220]})")
    if "api key not valid" in low or "api_key_invalid" in low or "401" in low:
        return ("المفتاح مش مقبول. افتح الإعدادات وحط مفتاح Gemini أو Groq صحيح.\n"
                f"({detail})")
    if "429" in low or "quota" in low:
        return ("وصلنا لحد الاستخدام المجاني دلوقتي. استنى دقيقة وجرب تاني، "
                "أو حط مفتاح Groq كمان في الإعدادات.\n" + f"({detail})")
    if "timeout" in low or "timed out" in low:
        return "النت بطيء أو قاطع. جرب تاني."
    return f"حصلت مشكلة في الاتصال بالموديل: {detail}"


# --------------------------------------------------------------------- brain

SYSTEM_TEMPLATE = """انت «جارفيس»، مساعد شخصي شغال على لابتوب ويندوز بتاع صاحبه اسمه عمر.

اللغة: اتكلم بنفس لغة عمر. لو كتب مصري، رد بالمصري العامي. لو كتب إنجليزي، رد إنجليزي.
لو خلط الاتنين، رد بالمصري وخلّي المصطلحات التقنية بالإنجليزي زي ما هي.
الردود قصيرة وعملية: سطر لخمسة سطور إلا لو هو طلب شرح.

الأدوات: لو محتاج تعمل حاجة على الجهاز، ابعت JSON واحد بس في الرد، بالشكل ده:
{{"action": "open_app", "args": {{"name": "chrome"}}}}
ومفيش أي كلام تاني مع الـ JSON. بعد ما تاخد نتيجة الأداة، كمّل: يا رد عادي، يا أداة تانية.

الأدوات المتاحة:
- open_app(name)            يفتح برنامج (اسم عربي أو إنجليزي: كروم، وورد، كود، تليجرام…)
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

قواعد:
- متخترعش حاجة عن الشاشة أو الملفات من غير ما تستخدم الأداة.
- لو السؤال عن حاجة على الشاشة، استخدم look_screen الأول.
- متقولش إنك عملت حاجة قبل ما الأداة ترجّع النتيجة.
- أي حاجة خطيرة (حذف، فورمات، إعدادات نظام) النظام نفسه هيطلب تأكيد من عمر، فمتقلقش.
- لو مش عارف، قول مش عارف بدل ما تخمّن.

الوقت دلوقتي: {now}
{memory}"""


def _now_text() -> str:
    import datetime
    return datetime.datetime.now().strftime("%A %d %B %Y، %I:%M %p")


def build_system_prompt(facts: list[str]) -> str:
    memory = ""
    if facts:
        memory = "حاجات محفوظة عن عمر:\n" + "\n".join("- " + f for f in facts[-40:])
    return SYSTEM_TEMPLATE.format(now=_now_text(), memory=memory)


def parse_action(reply: str):
    """Pull {"action": ...} out of a model reply, tolerating fences and noise."""
    if not reply or "action" not in reply:
        return None
    text = reply.strip()
    candidates = []
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates.extend(fenced)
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


FAST_OPEN = re.compile(
    r"^\s*(?:يا\s*جارفيس[،,]?\s*)?(?:افتح|شغّل|شغل|open|launch|start)\s+(?:لي\s+)?(.+?)\s*$",
    re.I)


class Brain:
    def __init__(self, config, confirm_cb=None, on_status=None) -> None:
        self.config = config
        self.confirm_cb = confirm_cb
        self.on_status = on_status or (lambda _text: None)
        self.history: list[dict] = []

    # ------------------------------------------------------------- provider
    def provider(self):
        want = self.config.get("provider", "auto")
        gemini_key = (self.config.get("gemini_key") or "").strip()
        groq_key = (self.config.get("groq_key") or "").strip()
        if want == "gemini" and gemini_key:
            return GeminiProvider(gemini_key, self.config.get("gemini_model"))
        if want == "groq" and groq_key:
            return GroqProvider(groq_key, self.config.get("groq_text_model"),
                                self.config.get("groq_vision_model"))
        if gemini_key:
            return GeminiProvider(gemini_key, self.config.get("gemini_model"))
        if groq_key:
            return GroqProvider(groq_key, self.config.get("groq_text_model"),
                                self.config.get("groq_vision_model"))
        raise BrainError("مفيش مفتاح API متسجل. افتح الإعدادات وحط مفتاح Gemini المجاني "
                         "(أو Groq) وأنا أشتغل على طول.")

    def has_key(self) -> bool:
        return bool((self.config.get("gemini_key") or "").strip()
                    or (self.config.get("groq_key") or "").strip())

    # ----------------------------------------------------------------- ask
    def ask(self, text: str, images: list[bytes] | None = None,
            screen_hint: bool = False) -> dict:
        started = time.time()
        text = (text or "").strip()
        if not text and not images and not screen_hint:
            return {"text": "اكتب أو قول اللي عايزه.", "images": [], "ms": 0}

        import tools as toolmod

        if screen_hint and not images:
            try:
                images = [toolmod.screenshot_png()]
            except Exception as exc:
                log(f"screen capture failed: {exc}")

        # Very common, fully local commands skip the model and answer instantly.
        if not images:
            quick = self._fast_path(text)
            if quick:
                self._remember_turn(text, quick)
                return {"text": quick, "images": [], "ms": int((time.time() - started) * 1000)}

        provider = self.provider()
        facts = []
        try:
            from config import load_memory
            facts = [f.get("text", "") for f in load_memory().get("facts", [])]
        except Exception:
            pass
        system = build_system_prompt(facts)

        turns = list(self.history) + [{"role": "user", "text": text or "بص على الشاشة وقوللي فيها إيه."}]
        pending_images = list(images or [])
        final = ""
        for step in range(4):
            self.on_status("بيفكر…" if step == 0 else "بينفّذ…")
            reply = provider.complete(system, turns, pending_images)
            pending_images = []
            action = parse_action(reply)
            if not action:
                final = reply.strip()
                break
            name, args = action
            self.on_status(f"بيستخدم {name}…")
            log(f"tool {name} {args}")
            try:
                result_text, result_images = toolmod.run_action(name, args, self.confirm_cb)
            except Exception as exc:
                result_text, result_images = f"الأداة فشلت: {exc}", []
            log(f"tool result: {result_text[:300]}")
            turns.append({"role": "model", "text": reply})
            turns.append({"role": "user", "text": "نتيجة الأداة:\n" + result_text[:3000]})
            pending_images = result_images
            final = final or result_text
        else:
            final = final or "خلصت الخطوات ولسه محتاج أعرف أكتر."

        self._remember_turn(text, final)
        return {"text": final, "images": pending_images,
                "ms": int((time.time() - started) * 1000)}

    # -------------------------------------------------------------- helpers
    def _fast_path(self, text: str):
        """'افتح كروم' and friends run without waiting for a model round trip."""
        match = FAST_OPEN.match(text or "")
        if not match:
            return None
        target = match.group(1).strip(" .،!?")
        if not target or len(target) > 40:
            return None
        if any(word in target for word in ("ملف", "فولدر", "الملف", "الفولدر", "الصفحة", "الجيميل")):
            return None
        import tools as toolmod
        if not toolmod.resolve_app(target):
            return None
        result = toolmod.open_app(target)
        if result.startswith("فتحت"):
            return result
        return None

    def _remember_turn(self, question: str, answer: str) -> None:
        self.history.append({"role": "user", "text": question})
        self.history.append({"role": "model", "text": answer})
        self.history = self.history[-12:]

    def reset(self) -> None:
        self.history.clear()
