"""Speech through ElevenLabs, with the free monthly allowance respected.

The free plan gives about 10,000 characters a month, which is roughly ten
minutes of talking, so this module:

  * counts every character it sends and stops at a safe ceiling for the month,
  * speaks a short version of a long answer instead of reading an essay,
  * never speaks errors, logs or tool output,
  * falls back to the offline Windows voice the moment anything goes wrong.

No key: the caller keeps using the built-in voice, nothing changes.
"""
from __future__ import annotations

import datetime
import json
import urllib.error
import urllib.request

from config import log

API = ("https://api.elevenlabs.io/v1/text-to-speech/{voice}"
       "?output_format=mp3_44100_128")
DEFAULT_MODEL = "eleven_turbo_v2_5"
# 10k a month on the free plan; keep a little back so a long month still speaks.
MONTHLY_LIMIT = 9500
MAX_CHARS_PER_REPLY = 600


class SpeechError(Exception):
    pass


def month_key() -> str:
    return datetime.date.today().strftime("%Y-%m")


def used_this_month(config) -> int:
    if config.get("eleven_month") != month_key():
        return 0
    try:
        return int(config.get("eleven_chars_used") or 0)
    except (TypeError, ValueError):
        return 0


def add_used(config, count: int) -> None:
    if config.get("eleven_month") != month_key():
        config.set("eleven_month", month_key())
        config.set("eleven_chars_used", 0)
    config.set("eleven_chars_used", used_this_month(config) + max(0, int(count)))
    config.save()


def remaining(config) -> int:
    return max(0, MONTHLY_LIMIT - used_this_month(config))


SPOKEN_WORDS = 25          # the ear gets a headline, not the essay
SPOKEN_CHARS = 200


def _clip(text: str) -> str:
    words = text.split()
    if len(words) > SPOKEN_WORDS:
        text = " ".join(words[:SPOKEN_WORDS]).rstrip("،,") + "…"
    if len(text) > SPOKEN_CHARS:
        text = text[:SPOKEN_CHARS].rsplit(" ", 1)[0] + "…"
    return text.strip()


def short_version(text: str) -> str:
    """What the voice says: one or two sentences, about 25 words.

    The whole answer stays on screen. This also keeps the free ElevenLabs
    characters for the replies that matter.
    """
    import re
    text = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    text = re.sub(r"[#*_>`]", "", text).strip()
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    bullets = [line for line in lines
               if line[:1] in "-•*·" or re.match(r"^\d+[.)]", line)]
    if len(bullets) >= 2:
        first = bullets[0].lstrip("-•*· ").strip()
        first = re.sub(r"^\d+[.)]\s*", "", first)
        return _clip(f"لقيت {len(bullets)} نتايج، أهمهم {first}")
    spoken = ""
    for piece in re.split(r"(?<=[.!?؟])\s+", text):
        candidate = (spoken + " " + piece).strip()
        if spoken and (len(candidate.split()) > SPOKEN_WORDS
                       or len(candidate) > SPOKEN_CHARS):
            break
        spoken = candidate
        if len(spoken.split()) >= SPOKEN_WORDS or len(spoken) >= SPOKEN_CHARS:
            break
    return _clip(spoken or text)


def synthesize(text: str, config) -> bytes | None:
    """Return mp3 bytes, or None when ElevenLabs is not usable right now."""
    key = (config.get("eleven_key") or "").strip()
    voice = (config.get("eleven_voice_id") or "").strip()
    if not key or not voice:
        return None
    text = short_version(text)
    if not text:
        return None
    if remaining(config) < len(text) + 20:
        log("elevenlabs monthly allowance reached; using the built-in voice")
        return None
    model = (config.get("eleven_model") or DEFAULT_MODEL).strip()
    payload = {"text": text, "model_id": model,
               "voice_settings": {"stability": 0.45, "similarity_boost": 0.75}}
    request = urllib.request.Request(
        API.format(voice=voice), data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"xi-api-key": key, "Content-Type": "application/json",
                 "Accept": "audio/mpeg", "User-Agent": "jarvis-desktop/1.5"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            audio = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        log(f"elevenlabs HTTP {exc.code}: {detail}")
        return None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log(f"elevenlabs failed: {exc}")
        return None
    if not audio or len(audio) < 500:
        return None
    add_used(config, len(text))
    return audio


def status_text(config) -> str:
    if not (config.get("eleven_key") or "").strip():
        return "الصوت: صوت الويندوز (مفيش مفتاح ElevenLabs)"
    return (f"ElevenLabs — استخدمت {used_this_month(config)} من {MONTHLY_LIMIT} حرف "
            f"الشهر ده")
