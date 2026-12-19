"""Talking to the model, out loud as it types.

Two free providers, both streaming so the first words reach the window in about
a second instead of after the whole answer:

  * Groq   - very fast text, free tier, no card. The default for plain chat.
  * Gemini - slower but sees images, so it is used for the screen and PDFs.

Every call reports how long the first token took (ttft) and how long the whole
answer took, so the window can show real numbers instead of guessing.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request

from config import log

GROQ_BASE = "https://api.groq.com/openai/v1"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class BrainError(Exception):
    """Something the owner can act on: a missing key, a dead model, no network."""


def _friendly(detail: str) -> str:
    low = detail.lower()
    if "no longer available" in low or ("404" in low and "model" in low) or "not found" in low:
        return ("الموديل اللي في الإعدادات مش متاح لحسابك دلوقتي.\n"
                "افتح الإعدادات وغيّر اسم الموديل (مثلًا: gemini-3.5-flash-lite "
                "أو llama-3.3-70b-versatile).\n"
                f"({detail[:200]})")
    if "api key not valid" in low or "api_key_invalid" in low or "401" in low or "invalid api key" in low:
        return "المفتاح مش مقبول. افتح الإعدادات وحط مفتاح صحيح.\n" + f"({detail[:200]})"
    if "429" in low or "quota" in low or "rate limit" in low:
        return ("وصلنا لحد الاستخدام المجاني دلوقتي. استنى دقيقة وجرب تاني.\n"
                + f"({detail[:200]})")
    if "timed out" in low or "timeout" in low:
        return "النت بطيء أو قاطع. جرب تاني."
    return "حصلت مشكلة في الاتصال بالموديل: " + detail[:300]


def _open(request, timeout=60):
    return urllib.request.urlopen(request, timeout=timeout)


# ------------------------------------------------------------------- groq

class GroqProvider:
    name = "Groq"
    sees_images = True

    def __init__(self, key: str, text_model: str, vision_model: str = "",
                 base: str = GROQ_BASE, label: str = "") -> None:
        self.key = key
        self.text_model = text_model
        self.vision_model = vision_model
        self.base = base.rstrip("/")
        self.name = label or f"Groq ({text_model.split('/')[-1]})"

    def _messages(self, system: str, turns: list, images: list) -> list:
        messages = [{"role": "system", "content": system}]
        for turn in turns:
            messages.append({"role": "user" if turn["role"] == "user" else "assistant",
                             "content": turn["text"]})
        if images:
            content = [{"type": "text", "text": "(دي صورة الشاشة أو الملف الحالي)"}]
            for png in images[:3]:
                encoded = base64.b64encode(png).decode("ascii")
                content.append({"type": "image_url",
                                "image_url": {"url": "data:image/png;base64," + encoded}})
            messages.append({"role": "user", "content": content})
        return messages

    def stream(self, system: str, turns: list, images: list, on_delta=None) -> dict:
        model = (self.vision_model or self.text_model) if images else self.text_model
        payload = {
            "model": model,
            "messages": self._messages(system, turns, images),
            "stream": True,
            "temperature": 0.35,
            "max_tokens": 700,
        }
        # The gpt-oss models think out loud unless told to keep it short, and
        # then the answer comes back empty when the token cap is hit.
        if "gpt-oss" in model:
            payload["reasoning_effort"] = "low"
        request = urllib.request.Request(
            self.base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer " + self.key,
                     "Content-Type": "application/json",
                     "Accept": "text/event-stream",
                     "User-Agent": "jarvis-desktop/1.2"})
        started = time.time()
        first = None
        pieces = []
        try:
            with _open(request) as response:
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = (choices[0].get("delta") or {}).get("content")
                    if not delta:
                        continue
                    if first is None:
                        first = time.time()
                    pieces.append(delta)
                    if on_delta:
                        on_delta(delta)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            raise BrainError(_friendly(f"HTTP {exc.code}: {detail}"))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BrainError(_friendly(str(exc)))
        total = time.time()
        return {"text": "".join(pieces),
                "model": model,
                "ttft_ms": int(((first or total) - started) * 1000),
                "total_ms": int((total - started) * 1000)}


# ------------------------------------------------------------------ gemini

class GeminiProvider:
    name = "Gemini"
    sees_images = True

    def __init__(self, key: str, model: str, base: str = GEMINI_BASE) -> None:
        self.key = key
        self.model = model
        self.base = base.rstrip("/")

    def _contents(self, turns: list, images: list) -> list:
        contents = []
        for turn in turns:
            role = "user" if turn["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": turn["text"]}]})
        if images:
            parts = [{"text": "(دي صورة الشاشة أو الملف الحالي)"}]
            for png in images[:4]:
                parts.append({"inline_data": {"mime_type": "image/png",
                                              "data": base64.b64encode(png).decode("ascii")}})
            contents.append({"role": "user", "parts": parts})
        return contents

    def stream(self, system: str, turns: list, images: list, on_delta=None) -> dict:
        url = (f"{self.base}/{self.model}:streamGenerateContent?alt=sse&key={self.key}")
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": self._contents(turns, images),
            "generationConfig": {"temperature": 0.35, "maxOutputTokens": 700},
        }
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                     "User-Agent": "jarvis-desktop/1.2"})
        started = time.time()
        first = None
        pieces = []
        try:
            with _open(request) as response:
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if not body:
                        continue
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    for candidate in chunk.get("candidates") or []:
                        for part in (candidate.get("content") or {}).get("parts") or []:
                            text = part.get("text")
                            if not text:
                                continue
                            if first is None:
                                first = time.time()
                            pieces.append(text)
                            if on_delta:
                                on_delta(text)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            raise BrainError(_friendly(f"HTTP {exc.code}: {detail}"))
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BrainError(_friendly(str(exc)))
        total = time.time()
        return {"text": "".join(pieces),
                "model": self.model,
                "ttft_ms": int(((first or total) - started) * 1000),
                "total_ms": int((total - started) * 1000)}


# ------------------------------------------------------------------ picking

def make_chain(config, wants_images: bool = False) -> list:
    """Providers in the order to try them.

    Text: Groq's smart model, then Groq's spare model (its own daily quota), then
    Gemini. Pictures and the screen: Gemini, because Groq has no vision model on
    the free tier any more.
    """
    gemini_key = (config.get("gemini_key") or "").strip()
    groq_key = (config.get("groq_key") or "").strip()
    choice = config.get("provider", "auto")
    chain = []

    def gemini():
        return GeminiProvider(gemini_key, config.get("gemini_model"))

    def groq_main():
        return GroqProvider(groq_key, config.get("groq_text_model"), "",
                            label="Groq")

    def groq_spare():
        return GroqProvider(groq_key, config.get("groq_fast_model") or "qwen/qwen3.8-27b",
                            "", label="Groq (احتياطي)")

    if wants_images:
        if not gemini_key:
            raise BrainError("الصور والشاشة محتاجة مفتاح Gemini. حطه في الإعدادات "
                             "(مجاني، من aistudio.google.com).")
        return [gemini()]
    if choice == "gemini" and gemini_key:
        chain.append(gemini())
    elif choice == "groq" and groq_key:
        chain.append(groq_main())
        chain.append(groq_spare())
    else:
        if groq_key:
            chain.append(groq_main())
            if (config.get("groq_fast_model") or "").strip():
                chain.append(groq_spare())
        if gemini_key:
            chain.append(gemini())
    if not chain:
        raise BrainError("مفيش مفتاح API متسجل. افتح الإعدادات وحط مفتاح Groq (الأسرع) "
                         "أو Gemini، وأنا أشتغل على طول.")
    return chain


def make_provider(config, wants_images: bool = False):
    return make_chain(config, wants_images)[0]


def fallback_provider(config, wants_images: bool):
    """The other one, if the first choice fails mid-conversation."""
    try:
        primary = make_provider(config, wants_images)
    except BrainError:
        return None
    gemini_key = (config.get("gemini_key") or "").strip()
    groq_key = (config.get("groq_key") or "").strip()
    if isinstance(primary, GroqProvider) and gemini_key:
        return GeminiProvider(gemini_key, config.get("gemini_model"))
    if isinstance(primary, GeminiProvider) and groq_key and not wants_images:
        return GroqProvider(groq_key, config.get("groq_text_model"),
                            config.get("groq_vision_model"))
    return None
