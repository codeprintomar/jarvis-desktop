"""Ask the real model one word, so an empty answer fails the build.

Runs only when GROQ_API_KEY is set in the environment (a repository secret).
One tiny request per build, free tier, no card.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from providers import GroqProvider

key = os.environ.get("GROQ_API_KEY", "").strip()
if not key:
    print("live check: no GROQ_API_KEY in this build, skipping (set the repository "
          "secret to turn it on)")
    raise SystemExit(0)

model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
print(f"live check: asking {model} for one word")
result = GroqProvider(key, model).stream(
    "You are a test. Answer in one short word.", [{"role": "user", "text": "hi"}], [])
text = (result.get("text") or "").strip()
print(f"live check: reply={text[:80]!r} finish={result.get('finish_reason')} "
      f"usage={result.get('usage')}")
if not text:
    print("live check: FAILED - the real endpoint answered with nothing")
    raise SystemExit(1)
print("live check: ok")
