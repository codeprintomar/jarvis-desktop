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
import socket
import time
import urllib.error
import urllib.request

from config import log

GROQ_BASE = "https://api.groq.com/openai/v1"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class BrainError(Exception):
    """Something the owner can act on: a missing key, a dead model, no network."""

    def __init__(self, message: str, kind: str = "other") -> None:
        super().__init__(message)
        self.kind = kind


def classify(detail: str) -> str:
    """Which kind of failure this is, so the window can say the right thing."""
    low = (detail or "").lower()
    if "429" in low or "rate limit" in low or "quota" in low or "too many requests" in low:
        return "rate_limit"
    if "401" in low or "403" in low or "api key" in low or "api_key_invalid" in low:
        return "auth"
    if "404" in low or "not found" in low or "no longer available" in low:
        return "model"
    if "timed out" in low or "timeout" in low or "urlopen error" in low or "getaddrinfo" in low:
        return "network"
    return "other"


def is_daily_limit(detail: str) -> bool:
    low = (detail or "").lower()
    return any(word in low for word in ("per day", "(tpd)", "(rpd)", "tokens per day",
                                        "requests per day", "daily"))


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
        if is_daily_limit(detail):
            return ("الحد المجاني للموديل ده خلص للنهارده — كل موديل له حد يومي لوحده.\n"
                    "بجرب موديل تاني على طول، ولو الكل خلص: استنى بكرة، أو ضيف مفتاح "
                    "Gemini من الإعدادات يبقى احتياطي دائم.\n"
                    + f"({detail[:200]})")
        return ("الموديل مشغول دلوقتي (حد الطلبات في الدقيقة). بجرب موديل تاني…\n"
                + f"({detail[:200]})")
    if "timed out" in low or "timeout" in low:
        return "النت بطيء أو قاطع. جرب تاني."
    if "invalid argument" in low or "invalid_argument" in low:
        return ("جوجل رفضت الطلب (400) — غالبًا إعداد مش مدعوم في الموديل ده. "
                "الصور محتاجة موديل Gemini بيشوف: جرّب gemini-3.5-flash-lite أو "
                "gemini-2.5-flash من الإعدادات.\n" + f"({detail[:200]})")
    return "حصلت مشكلة في الاتصال بالموديل: " + detail[:300]


def _shrink_image(data: bytes, max_side: int = 1400, quality: int = 82):
    """Screenshots are large; send a smaller JPEG so the request stays valid."""
    try:
        from PyQt5.QtCore import QBuffer, QIODevice, Qt
        from PyQt5.QtGui import QImage
        image = QImage.fromData(data)
        if image.isNull():
            return data, "image/png"
        if image.width() > max_side or image.height() > max_side:
            image = image.scaled(max_side, max_side, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if image.save(buffer, "JPEG", quality):
            shrunk = bytes(buffer.data())
            buffer.close()
            if shrunk:
                return shrunk, "image/jpeg"
    except Exception:
        pass
    return data, "image/png"


def _open(request, timeout=60):
    return urllib.request.urlopen(request, timeout=timeout)


def _error_body(exc) -> str:
    """The provider's own explanation, read exactly once.

    urllib lets the body be read only once, so remember it on the exception:
    reading it twice is how a 429 turned into "HTTP 429: " with no detail.
    """
    cached = getattr(exc, "jarvis_body", None)
    if cached is not None:
        return cached
    try:
        text = exc.read().decode("utf-8", "replace")[:400]
    except Exception:
        text = ""
    try:
        exc.jarvis_body = text
    except Exception:
        pass
    return text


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
            text = turn.get("text") or ""
            if not text.strip() and turn.get("role") != "user":
                continue                 # an empty assistant turn teaches silence
            messages.append({"role": "user" if turn["role"] == "user" else "assistant",
                             "content": text})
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
            # gpt-oss thinks before it answers, and that thinking is paid for out
            # of max_tokens. A small cap gets spent entirely on thinking and the
            # answer comes back empty - that is exactly what the owner saw.
            "max_tokens": 1500 if "gpt-oss" in model else 1200,
            "stream_options": {"include_usage": True},
        }
        if "gpt-oss" in model:
            payload["reasoning_effort"] = "low"
        elif "qwen3" in model:
            payload["reasoning_effort"] = "none"       # this model thinks by default
        try:
            return self._attempt(model, payload, on_delta)
        except urllib.error.HTTPError as exc:
            detail = _error_body(exc)
            if exc.code != 400:
                raise BrainError(_friendly(f"HTTP {exc.code}: {detail}"),
                                 classify(f"HTTP {exc.code}: {detail}"))
            # A model that does not know these fields: ask again with the plain
            # request instead of failing the whole reply.
            log(f"Groq rejected the extra fields ({detail[:200]}); retrying plain")
            payload.pop("stream_options", None)
            payload.pop("reasoning_effort", None)
            try:
                return self._attempt(model, payload, on_delta)
            except urllib.error.HTTPError as again:
                detail = f"HTTP {again.code}: {_error_body(again)}"
                raise BrainError(_friendly(detail), classify(detail))

    def complete(self, system: str, turns: list, images: list) -> dict:
        """One non-streaming call.

        Used when the stream came back with nothing: the same request without
        streaming is a different code path on the provider side and it is the one
        the settings test has always proved works.
        """
        model = (self.vision_model or self.text_model) if images else self.text_model
        payload = {
            "model": model,
            "messages": self._messages(system, turns, images),
            "stream": False,
            "temperature": 0.35,
            "max_tokens": 1500 if "gpt-oss" in model else 1200,
        }
        if "gpt-oss" in model:
            payload["reasoning_effort"] = "low"
        elif "qwen3" in model:
            payload["reasoning_effort"] = "none"
        request = urllib.request.Request(
            self.base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Authorization": "Bearer " + self.key,
                     "Content-Type": "application/json",
                     "User-Agent": "jarvis-desktop/1.5"})
        started = time.time()
        with _open(request, timeout=60) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        choice = (data.get("choices") or [{}])[0] or {}
        text = ((choice.get("message") or {}).get("content") or "")
        usage = data.get("usage") or {}
        log(f"{self.name} (plain): model={model} chars={len(text)} "
            f"finish={choice.get('finish_reason') or '-'} "
            f"completion_tokens={usage.get('completion_tokens', '-')}")
        return {"text": text, "model": model,
                "finish_reason": str(choice.get("finish_reason") or ""),
                "usage": usage,
                "ttft_ms": int((time.time() - started) * 1000),
                "total_ms": int((time.time() - started) * 1000)}

    def _attempt(self, model: str, payload: dict, on_delta=None) -> dict:
        request = urllib.request.Request(
            self.base + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer " + self.key,
                     "Content-Type": "application/json",
                     "Accept": "text/event-stream",
                     "User-Agent": "jarvis-desktop/1.5"})
        started = time.time()
        first = None
        pieces = []
        finish = ""
        usage = {}
        thinking_chars = 0
        tail = ""
        chunks = 0
        try:
            with _open(request, timeout=20) as response:
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    chunks += 1
                    tail = line[:400]
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if body == "[DONE]":
                        break
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    if chunk.get("usage"):
                        usage = chunk["usage"] or {}
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    if choice.get("finish_reason"):
                        finish = str(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    thought = delta.get("reasoning") or delta.get("reasoning_content")
                    if thought:
                        thinking_chars += len(thought)
                    text = delta.get("content")
                    if not text:
                        continue
                    if first is None:
                        first = time.time()
                    pieces.append(text)
                    if on_delta:
                        on_delta(text)
        except urllib.error.HTTPError as exc:
            log(f"Groq HTTP {exc.code}: {_error_body(exc)}")
            raise
        except socket.timeout as exc:
            # The connection went quiet mid-answer. Keep whatever already came
            # through instead of throwing the reply away.
            if not pieces:
                log(f"Groq stream stalled before any text: {exc}")
                raise BrainError("الاتصال بالموديل وقف قبل ما يرد.", "network")
            log(f"Groq stream stalled after {len(''.join(pieces))} characters; keeping them")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            log(f"Groq network error: {exc}")
            raise BrainError(_friendly(str(exc)), classify(str(exc)))
        total = time.time()
        text = "".join(pieces)
        log(f"{self.name}: model={model} chars={len(text)} chunks={chunks} finish={finish or '-'} "
            f"prompt_tokens={usage.get('prompt_tokens', '-')} "
            f"completion_tokens={usage.get('completion_tokens', '-')} "
            f"reasoning_chars={thinking_chars} "
            f"ttft_ms={int(((first or total) - started) * 1000)}")
        if not text.strip():
            log(f"{self.name}: EMPTY reply (finish={finish or '-'}, "
                f"reasoning_chars={thinking_chars}), last chunk: {tail}")
        return {"text": text,
                "model": model,
                "finish_reason": finish,
                "usage": usage,
                "reasoning_chars": thinking_chars,
                "raw_tail": tail,
                "ttft_ms": int(((first or total) - started) * 1000),
                "total_ms": int((total - started) * 1000)}


# ------------------------------------------------------------------ gemini

class GeminiProvider:
    """Gemini, for the screen, PDFs and anything with a picture.

    Two hard-won rules are baked in here:
      * never send generationConfig.thinkingConfig with a budget of 0 - Gemini 3.x
        rejects it with 400 INVALID_ARGUMENT ("Request contains an invalid
        argument"), which is exactly what broke "بص على الشاشة";
      * screenshots are big, so they are shrunk and sent as JPEG before base64.
    """

    name = "Gemini"
    sees_images = True
    VISION_FALLBACKS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash")

    def __init__(self, key: str, model: str, base: str = GEMINI_BASE) -> None:
        self.key = key
        self.model = model
        self.base = base.rstrip("/")

    # -- payload
    def _contents(self, turns: list, images: list) -> list:
        contents = []
        for turn in turns:
            text = turn.get("text") or ""
            if not text.strip() and turn.get("role") != "user":
                continue
            role = "user" if turn["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": text}]})
        if images:
            parts = [{"text": "(دي صورة الشاشة أو الملف الحالي)"}]
            for raw in images[:3]:
                data, mime = _shrink_image(raw)
                parts.append({"inline_data": {"mime_type": mime,
                                              "data": base64.b64encode(data).decode("ascii")}})
            contents.append({"role": "user", "parts": parts})
        return contents

    @staticmethod
    def _generation_config() -> dict:
        # No thinkingConfig: gemini-3.x refuses thinkingBudget=0 and the default
        # behaviour is fine. A generous cap leaves room for a detailed answer.
        return {"temperature": 0.35, "maxOutputTokens": 2000}

    @staticmethod
    def _shape(turns: list, images: list, config: dict) -> str:
        sizes = ",".join(str(max(1, len(image) // 1024)) for image in images) or "-"
        return (f"turns={len(turns)} images={len(images)} image_kb={sizes} "
                f"config_keys={sorted(config)}")

    # -- one request
    def _stream_once(self, model: str, system: str, turns: list, images: list,
                     on_delta=None) -> dict:
        config = self._generation_config()
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": self._contents(turns, images),
            "generationConfig": config,
        }
        url = f"{self.base}/{model}:streamGenerateContent?alt=sse&key={self.key}"
        request = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                     "User-Agent": "jarvis-desktop/1.5"})
        started = time.time()
        first = None
        pieces = []
        finish = ""
        usage = {}
        tail = ""
        try:
            with _open(request, timeout=20) as response:
                for raw in response:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    tail = line[:400]
                    if not line.startswith("data:"):
                        continue
                    body = line[5:].strip()
                    if not body:
                        continue
                    try:
                        chunk = json.loads(body)
                    except ValueError:
                        continue
                    if chunk.get("usageMetadata"):
                        usage = chunk["usageMetadata"] or {}
                    for candidate in chunk.get("candidates") or []:
                        if candidate.get("finishReason"):
                            finish = str(candidate["finishReason"])
                        for part in (candidate.get("content") or {}).get("parts") or []:
                            text = part.get("text")
                            if not text:
                                continue
                            if first is None:
                                first = time.time()
                            pieces.append(text)
                            if on_delta:
                                on_delta(text)
        except socket.timeout as exc:
            if not pieces:
                raise BrainError("الاتصال بالموديل وقف قبل ما يرد.", "network")
            log(f"Gemini stream stalled after {len(''.join(pieces))} characters; keeping them")
        total = time.time()
        text = "".join(pieces)
        log(f"{self.name}: model={model} chars={len(text)} finish={finish or '-'} "
            f"prompt_tokens={usage.get('promptTokenCount', '-')} "
            f"completion_tokens={usage.get('candidatesTokenCount', '-')} "
            f"ttft_ms={int(((first or total) - started) * 1000)}")
        if not text.strip():
            log(f"{self.name}: EMPTY reply (finish={finish or '-'}, tail: {tail})")
        return {"text": text, "model": model, "finish_reason": finish, "usage": usage,
                "ttft_ms": int(((first or total) - started) * 1000),
                "total_ms": int((total - started) * 1000)}

    def stream(self, system: str, turns: list, images: list, on_delta=None) -> dict:
        models = [self.model]
        if images:
            models += [name for name in self.VISION_FALLBACKS if name != self.model]
        last_detail = ""
        for model in models:
            try:
                return self._stream_once(model, system, turns, images, on_delta)
            except urllib.error.HTTPError as exc:
                detail = _error_body(exc)
                last_detail = f"HTTP {exc.code}: {detail}"
                log(f"Gemini {model} {last_detail} | "
                    f"{self._shape(turns, images, self._generation_config())}")
                if exc.code not in (400, 404):
                    raise BrainError(_friendly(last_detail), classify(last_detail))
                continue                        # a different model may accept it
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise BrainError(_friendly(str(exc)), classify(str(exc)))
        raise BrainError(_friendly(last_detail or "Gemini rejected the request"),
                         classify(last_detail))

    def complete(self, system: str, turns: list, images: list) -> dict:
        """One non-streaming call, for when the stream came back empty."""
        models = [self.model]
        if images:
            models += [name for name in self.VISION_FALLBACKS if name != self.model]
        last_detail = ""
        for model in models:
            payload = {
                "system_instruction": {"parts": [{"text": system}]},
                "contents": self._contents(turns, images),
                "generationConfig": self._generation_config(),
            }
            url = f"{self.base}/{model}:generateContent?key={self.key}"
            request = urllib.request.Request(
                url, data=json.dumps(payload).encode("utf-8"), method="POST",
                headers={"Content-Type": "application/json",
                         "User-Agent": "jarvis-desktop/1.5"})
            started = time.time()
            try:
                with _open(request, timeout=60) as response:
                    data = json.loads(response.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as exc:
                last_detail = f"HTTP {exc.code}: {_error_body(exc)}"
                log(f"Gemini (plain) {model} {last_detail}")
                continue
            text = ""
            finish = ""
            for candidate in data.get("candidates") or []:
                finish = str(candidate.get("finishReason") or finish)
                for part in (candidate.get("content") or {}).get("parts") or []:
                    text += part.get("text") or ""
            log(f"{self.name} (plain): model={model} chars={len(text)} finish={finish or '-'}")
            return {"text": text, "model": model, "finish_reason": finish,
                    "usage": data.get("usageMetadata") or {},
                    "ttft_ms": int((time.time() - started) * 1000),
                    "total_ms": int((time.time() - started) * 1000)}
        raise BrainError(_friendly(last_detail or "Gemini rejected the request"),
                         classify(last_detail))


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
        if groq_key:                       # last resort: the other free provider
            chain.append(groq_main())
    elif choice == "groq" and groq_key:
        chain.append(groq_main())
        chain.append(groq_spare())
        if gemini_key:                     # a spent daily quota must not stop him
            chain.append(gemini())
    else:
        if groq_key:
            chain.append(groq_main())
            spare = (config.get("groq_fast_model") or "").strip() or "qwen/qwen3.8-27b"
            main_model = (config.get("groq_text_model") or "").strip()
            if spare and spare != main_model:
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
