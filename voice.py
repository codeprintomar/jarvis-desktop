"""Speaking and listening.

Listening: the microphone is recorded locally, then turned into text by Groq's
Whisper (fast, free, understands Egyptian Arabic) or, when there is no Groq key,
by the free Google recognizer that ships with SpeechRecognition.

Speaking: edge-tts (free Microsoft voices, good Egyptian Arabic) played through
Qt's media player; if the network is down it falls back to the Windows voice.
"""
from __future__ import annotations

import asyncio
import io
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

from config import log

ARABIC_RE = re.compile(r"[\u0600-\u06FF]")

STT_PROMPT = ("جارفيس، افتح، اقفل، شغل، ابحث، ذكرني، منبه، كروم، وورد، إكسل، "
              "تيرمنال، سكرين شوت، الشاشة، الملف، الفولدر")


def has_arabic(text: str) -> bool:
    return bool(ARABIC_RE.search(text or ""))


def _pick_voice(text: str) -> str:
    return "ar-EG-SalmaNeural" if has_arabic(text) else "en-US-AriaNeural"


# ------------------------------------------------------------------ listening

def record_wav(max_seconds: float = 12.0, silence_after: float = 1.1,
               threshold: float = 0.012, stop_event=None) -> bytes:
    """Record from the default microphone until the owner stops talking."""
    import numpy as np
    import sounddevice as sd

    rate = 16000
    frames: list[bytes] = []
    chunk = int(rate * 0.1)
    spoken = False
    quiet_for = 0.0
    started = time.time()

    with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                           blocksize=chunk) as stream:
        while time.time() - started < max_seconds:
            if stop_event is not None and stop_event.is_set() and spoken:
                break                     # the owner let go of the keys
            data, _overflow = stream.read(chunk)
            frames.append(bytes(data))
            samples = np.frombuffer(data, dtype=np.int16).astype("float32") / 32768.0
            level = float((samples ** 2).mean()) ** 0.5
            if level > threshold:
                spoken = True
                quiet_for = 0.0
            elif spoken:
                quiet_for += 0.1
                if quiet_for >= silence_after:
                    break
    if not frames:
        return b""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"".join(frames))
    return buffer.getvalue()


def transcribe_groq(wav: bytes, key: str, model: str = "whisper-large-v3-turbo",
                    timeout: int = 12) -> str:
    if not key or len(wav) < 6000:
        return ""
    boundary = uuid.uuid4().hex
    fields = {"model": model, "response_format": "json", "temperature": "0",
              "prompt": STT_PROMPT}
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                     f"\r\n\r\n{value}\r\n".encode("utf-8"))
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                  'filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode("utf-8")
                 + wav + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": f"multipart/form-data; boundary={boundary}",
                 "User-Agent": "jarvis-desktop/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            import json
            return (json.loads(response.read().decode("utf-8")).get("text") or "").strip()
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        log(f"groq stt failed: {exc}")
        return ""


def transcribe_google(wav: bytes) -> str:
    try:
        import speech_recognition as sr
        recognizer = sr.Recognizer()
        audio = sr.AudioData(wav, 16000, 2)
        for language in ("ar-EG", "en-US"):
            try:
                text = recognizer.recognize_google(audio, language=language)
                if text.strip():
                    return text.strip()
            except sr.UnknownValueError:
                continue
            except sr.RequestError as exc:
                log(f"google stt failed: {exc}")
                return ""
    except Exception as exc:
        log(f"google stt import failed: {exc}")
    return ""


def listen(groq_key: str = "", max_seconds: float = 12.0, stop_event=None) -> str:
    wav = record_wav(max_seconds=max_seconds, stop_event=stop_event)
    if len(wav) < 8000:
        return ""
    text = transcribe_groq(wav, groq_key) if groq_key else ""
    if not text:
        text = transcribe_google(wav)
    return text.strip()


# ------------------------------------------------------------------- speaking

class Speaker:
    """Text-to-speech that plays one piece after another, in order.

    The chat window feeds it sentence by sentence while the model is still
    writing, so the first sentence is heard while the rest is being generated.
    """

    def __init__(self, config=None) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._queue: "list[str]" = []
        self._wake = threading.Event()
        self._stop = False
        self._player = None
        self._temp_files: list[str] = []
        self._engine = None
        self._worker = threading.Thread(target=self._loop, daemon=True)
        self._worker.start()

    # -- Qt media player (mp3 from edge-tts)
    def _ensure_player(self):
        if self._player is None:
            from PyQt5.QtCore import QUrl
            from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
            self._player = QMediaPlayer()
            self._player.setVolume(90)
        return self._player

    def say(self, text: str, enabled: bool = True) -> None:
        text = (text or "").strip()
        if not enabled or not text:
            return
        text = re.sub(r"```.*?```", " ", text, flags=re.S)
        text = re.sub(r"[#*_>`]", "", text).strip()[:600]
        if not text:
            return
        with self._lock:
            self._queue.append(text)
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop:
            self._wake.wait(1.0)
            self._wake.clear()
            while True:
                with self._lock:
                    if not self._queue:
                        break
                    text = self._queue.pop(0)
                try:
                    path = self._eleven_mp3(text)
                    if path:
                        self._play(path)
                        continue
                    path = self._edge_mp3(text)
                    if path:
                        self._play(path)
                    else:
                        self._sapi(text)
                except Exception as exc:
                    log(f"tts failed: {exc}")

    def _eleven_mp3(self, text: str):
        """ElevenLabs first when a key is set; None means 'use the free voice'."""
        if self.config is None:
            return None
        try:
            import speech
            audio = speech.synthesize(text, self.config)
        except Exception as exc:
            log(f"elevenlabs path failed: {exc}")
            return None
        if not audio:
            return None
        try:
            handle, path = tempfile.mkstemp(prefix="jarvis-eleven-", suffix=".mp3")
            with os.fdopen(handle, "wb") as fh:
                fh.write(audio)
            self._temp_files.append(path)
            return path
        except OSError:
            return None

    def _edge_mp3(self, text: str):
        try:
            import edge_tts
        except ImportError:
            return None
        try:
            handle, path = tempfile.mkstemp(prefix="jarvis-tts-", suffix=".mp3")
            os.close(handle)
            communicate = edge_tts.Communicate(text, _pick_voice(text))
            asyncio.run(communicate.save(path))
            self._temp_files.append(path)
            return path
        except Exception as exc:
            log(f"edge-tts failed: {exc}")
            return None

    def _play(self, path: str) -> None:
        from PyQt5.QtCore import QUrl
        from PyQt5.QtMultimedia import QMediaContent
        player = self._ensure_player()
        player.setMedia(QMediaContent(QUrl.fromLocalFile(path)))
        player.play()
        # keep the temp file until playback has had a chance to finish
        time.sleep(0.5)

    def _sapi(self, text: str) -> None:
        try:
            import pyttsx3
        except ImportError:
            return
        try:
            if self._engine is None:
                self._engine = pyttsx3.init()
            self._engine.say(text)
            self._engine.runAndWait()
        except Exception as exc:
            log(f"sapi tts failed: {exc}")

    def clear(self) -> None:
        with self._lock:
            self._queue.clear()

    def stop(self) -> None:
        self.clear()
        try:
            if self._player is not None:
                self._player.stop()
        except Exception:
            pass
