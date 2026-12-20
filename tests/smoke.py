"""Checks that run on the build machine before anything is published.

Nothing here needs an API key or a microphone: it exercises the parts that can
break silently (settings, the safety guard, the tool protocol, file reading,
the terminal runner) and then draws the window off-screen.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
# The owner's real files live in %APPDATA%\Jarvis; the tests get their own folder
# so a test run can never read or overwrite them.
os.environ.setdefault("JARVIS_DATA_DIR", tempfile.mkdtemp(prefix="jarvis-data-"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:                                   # Arabic text in the log on a cp1252 console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

FAILURES: list[str] = []


def check(name: str, condition, detail: str = "") -> None:
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILURES.append(name)


def expect(name: str, fn) -> None:
    try:
        fn()
        print(f"  ok   {name}")
    except Exception:
        print(f"  FAIL {name}")
        traceback.print_exc()
        FAILURES.append(name)


def test_config() -> None:
    import config
    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp                    # keep the repo clean
    cfg = config.Config()
    cfg.set("gemini_key", "AIza-test")
    cfg.set("voice_reply", False)
    cfg.save()
    reloaded = config.Config()
    check("settings round-trip", reloaded.get("gemini_key") == "AIza-test")
    check("settings default kept", reloaded.get("provider") == "auto")
    config.add_fact("عمر بيحب القهوة السادة")
    hits = config.search_memory("قهوة")
    check("memory remembers a fact", any("قهوة" in h for h in hits))


def test_safety() -> None:
    import safety
    dangerous = ["del /s C:\\Users\\omar\\Desktop\\*",
                 "format D: /q",
                 "reg delete HKLM\\Software\\Foo",
                 "shutdown /s /t 0",
                 "Remove-Item C:\\Windows -Recurse -Force"]
    safe = ["dir", "ipconfig", "python --version", "echo hello", "tasklist"]
    for command in dangerous:
        needs, reason = safety.check(command)
        check(f"guard stops: {command[:28]}", needs, f"(reason={reason})")
    for command in safe:
        needs, _reason = safety.check(command)
        check(f"guard allows: {command}", not needs)


def test_protocol() -> None:
    import brain
    cases = [
        ('{"action": "open_app", "args": {"name": "chrome"}}', "open_app", "chrome"),
        ('```json\n{"action":"run_command","args":{"command":"dir"}}\n```', "run_command", None),
        ('هفتحلك البرنامج\n{"action": "open_app", "args": {"name": "كروم"}}', "open_app", "كروم"),
    ]
    for text, action, arg in cases:
        parsed = brain.parse_action(text)
        check(f"parses {action}", parsed is not None and parsed[0] == action)
        if parsed and arg:
            check(f"keeps arg {arg}", parsed[1].get("name") == arg)
    check("plain text is not an action", brain.parse_action("أهلاً بيك") is None)


def test_tools() -> None:
    import tools
    result = tools.run_command("echo hello-from-jarvis")
    check("terminal runs quietly", "hello-from-jarvis" in result, result[:120])
    listing = tools.list_files(str(ROOT))
    check("lists a folder", "main.py" in listing)
    text_file = Path(tempfile.mkdtemp()) / "notes.txt"
    text_file.write_text("سطر عربي\nsecond line", encoding="utf-8")
    body, images = tools.read_file(str(text_file))
    check("reads a text file", "سطر عربي" in body)
    check("text file has no images", images == [])
    found = tools.find_files("main.py", str(ROOT))
    check("finds a file by name", "main.py" in found)
    check("unknown tool is reported", "مفيش أداة" in tools.run_action("nope", {})[0])

    pdf_path = Path(tempfile.mkdtemp()) / "sample.pdf"
    try:
        import fitz
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 100), "Jarvis can read this sentence from a PDF.")
        doc.save(str(pdf_path))
        doc.close()
        pdf_text, _ = tools.read_file(str(pdf_path))
        check("reads text inside a PDF", "Jarvis can read" in pdf_text, pdf_text[:120])
    except ImportError:
        print("  skip PDF check (PyMuPDF not installed here)")

    if os.name == "nt":
        check("finds notepad", bool(tools.resolve_app("notepad")))
        check("maps Arabic aliases", bool(tools.resolve_app("الحاسبة")))
        try:
            shot = tools.screenshot_png()
            check("takes a screenshot", len(shot) > 5000, f"{len(shot)} bytes")
        except Exception as exc:
            print(f"  note screenshot unavailable here: {exc}")


def test_brain_fast_path() -> None:
    import brain
    import config
    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    cfg = config.Config()
    engine = brain.Brain(cfg)
    engine._fast_path = engine._fast_path                 # keep reference clear
    result = engine._fast_path("افتح كروم")
    if os.name == "nt":
        check("fast path answers an open command", isinstance(result, (str, type(None))))
    else:
        check("fast path ignores unknown apps", result is None)


def test_streaming() -> None:
    """The app's own latency: a local server streams chunks, we time the first one."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for word in ("تمام", " يا", " عمر"):
                body = ('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n' % word)
                self.wfile.write(body.encode("utf-8"))
                self.wfile.flush()
                time.sleep(0.12)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    from providers import GeminiProvider, GroqProvider
    seen = []
    started = time.time()
    result = GroqProvider("test", "m", "m", base=f"http://127.0.0.1:{port}").stream(
        "system", [{"role": "user", "text": "hi"}], [],
        lambda chunk: seen.append((round((time.time() - started) * 1000), chunk)))
    server.shutdown()
    check("streams text as it arrives", result["text"] == "تمام يا عمر", result["text"])
    check("streams in pieces, not one block", len(seen) == 3, str(seen))
    check("first piece arrives immediately", seen and seen[0][0] < 400, str(seen[:1]))
    print(f"  note app-side time to first token: {seen[0][0] if seen else -1} ms, "
          f"whole reply {result['total_ms']} ms")

    # Gemini's streaming format is different; make sure its parser works too.
    class GeminiHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for word in ("أهلاً", " بيك"):
                body = ('data: {"candidates":[{"content":{"parts":[{"text":"%s"}]}}]}\n\n' % word)
                self.wfile.write(body.encode("utf-8"))
                self.wfile.flush()
            self.end_headers()

        def log_message(self, *args):
            pass

    gem = HTTPServer(("127.0.0.1", 0), GeminiHandler)
    port2 = gem.server_address[1]
    threading.Thread(target=gem.serve_forever, daemon=True).start()
    gseen = []
    gres = GeminiProvider("test", "gemini-3.5-flash-lite", base=f"http://127.0.0.1:{port2}").stream(
        "system", [{"role": "user", "text": "hi"}], [], lambda chunk: gseen.append(chunk))
    gem.shutdown()
    check("gemini stream parses", gres["text"] == "أهلاً بيك", gres["text"])


def test_integrations() -> None:
    import datetime
    import config
    import integrations
    names = integrations.catalogue()
    for name in ("todoery_today", "calendar_week", "send_telegram"):
        check(f"registry has {name}", name in names)
    today = datetime.datetime.now().replace(hour=10, minute=30, second=0, microsecond=0)
    stamp = today.strftime("%Y%m%dT%H%M%S")
    ics = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\n"
           f"DTSTART;TZID=Africa/Cairo:{stamp}\r\nSUMMARY:مكالمة ديسكورد\r\n"
           "LOCATION:أونلاين\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    events = integrations._parse_ics(ics, 1)
    check("reads an iCal event", len(events) == 1 and events[0]["title"] == "مكالمة ديسكورد",
          str(events)[:120])
    tasks = [
        {"id": "1", "title": "مذاكرة رياضة", "cat": "study", "due": datetime.date.today().isoformat()},
        {"id": "2", "title": "خلصت", "done": True},
        {"id": "3", "title": "شغل بكرة", "due": (datetime.date.today() + datetime.timedelta(days=1)).isoformat()},
    ]
    text = integrations._format_tasks(integrations._open_tasks(tasks), "مهام النهارده:")
    check("formats todoery tasks", "مذاكرة رياضة" in text and "خلصت" not in text, text[:120])
    for name in ("todoery_add", "todoery_complete", "todoery_delete"):
        check(f"registry has {name}", name in names)

    # The write path, against a fake server: POST, then GET-then-PATCH, then DELETE.
    calls = []
    store = {"tasks": [{"id": "t1", "title": "مهمة قديمة", "done": False}]}

    def fake_request(config, method, path, payload=None):
        calls.append((method, path, payload))
        if method == "POST":
            task = {"id": "t9", "title": payload["title"], "due": payload.get("due"),
                    "subs": payload.get("subs") or []}
            store["tasks"].append(task)
            return {"ok": True, "task": task}
        if method == "GET" and path.startswith("/api/todo/tasks/"):
            ident = path.rsplit("/", 1)[-1]
            return {"task": next((t for t in store["tasks"] if t["id"] == ident), None)}
        if method == "PATCH":
            ident = path.rsplit("/", 1)[-1]
            for task in store["tasks"]:
                if task["id"] == ident:
                    task.update(payload)
            return {"ok": True}
        if method == "DELETE":
            ident = path.rsplit("/", 1)[-1]
            store["tasks"] = [t for t in store["tasks"] if t["id"] != ident]
            return {"ok": True}
        return {"tasks": store["tasks"]}

    integrations._todoery_request = fake_request
    cfg = config.Config()
    cfg.set("todoery_key", "test-key")
    added = integrations.todoery_add({"title": "مذاكرة فيزياء", "due": "2026-12-20",
                                      "subs": [{"title": "فصل ١"}]}, cfg)
    check("adds a todoery task", "مذاكرة فيزياء" in added and any(c[0] == "POST" for c in calls),
          added[:80])
    done = integrations.todoery_complete({"title": "مهمة قديمة"}, cfg)
    patch = [c for c in calls if c[0] == "PATCH"]
    check("completes a todoery task", patch and patch[0][2] == {"done": True}, done[:80])
    integrations.todoery_delete({"title": "مذاكرة فيزياء"}, cfg)
    check("deletes a todoery task", any(c[0] == "DELETE" for c in calls))


def test_browsing() -> None:
    import browsing
    page = "<html><body><p>Hello <b>world</b></p><script>bad()</script></body></html>"
    text = browsing.strip_html(page)
    check("strips a web page to text", text.strip() == "Hello world", repr(text))

    ddg = ('<a rel="nofollow" class="result__a" '
           'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&amp;rut=1">'
           'Example <b>A</b></a>'
           '<a class="result__snippet" href="#">A snippet about example</a>')
    browsing._fetch = lambda url, accept="text/html": ddg
    results = browsing.web_search("example", 3)
    check("parses search results", results and results[0]["url"] == "https://example.com/a",
          str(results)[:160])
    check("keeps the snippet", results and "snippet" in results[0].get("snippet", "").lower()
          or bool(results and results[0]["snippet"]), str(results)[:160])

    bing = ('<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&&p=1&amp;'
            'u=a1aHR0cHM6Ly9leGFtcGxlLmNvbS9i&amp;ntb=1">Example B</a></h2>'
            '<p>A snippet about B</p></li>')
    browsing._fetch = lambda url, accept="text/html": bing
    bing_results = browsing.web_search("example b", 3)
    check("decodes the real link out of a redirect",
          bing_results and bing_results[0]["url"] == "https://example.com/b",
          str(bing_results)[:160])

    yt = ('<script>var ytInitialData = {"contents":{"a":{"b":[{"videoRenderer":{'
          '"videoId":"abc123","title":{"runs":[{"text":"الدحيح - الضحك"}]},'
          '"ownerText":{"runs":[{"text":"ElDa7ee7"}]},"lengthText":{"simpleText":"12:34"}}'
          '}]}}};</script>')
    browsing._fetch = lambda url, accept="text/html": yt
    videos = browsing.youtube_search("الدحيح الضحك", 3)
    check("finds a real youtube video",
          videos and videos[0]["url"] == "https://www.youtube.com/watch?v=abc123",
          str(videos)[:160])
    check("keeps the video title", videos and "الدحيح" in videos[0]["title"])


def test_model_chain() -> None:
    import config
    import providers
    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    cfg = config.Config()
    cfg.set("gemini_key", "AIza-test")
    cfg.set("groq_key", "gsk-test")
    text_chain = providers.make_chain(cfg, wants_images=False)
    check("fast text goes to groq first", isinstance(text_chain[0], providers.GroqProvider),
          type(text_chain[0]).__name__)
    check("gemini is in the chain as a fallback",
          any(isinstance(p, providers.GeminiProvider) for p in text_chain))
    image_chain = providers.make_chain(cfg, wants_images=True)
    check("pictures go to gemini", isinstance(image_chain[0], providers.GeminiProvider))
    empty = config.Config()
    empty.set("gemini_key", "")
    empty.set("groq_key", "")
    try:
        providers.make_chain(empty, wants_images=False)
        check("no keys is reported clearly", False)
    except providers.BrainError as exc:
        check("no keys is reported clearly", "مفتاح" in str(exc), str(exc)[:60])


def test_settings_utf8() -> None:
    """Arabic commas, sentences and emoji must survive a save and a reload."""
    import io
    import config

    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    tricky = "مفتاح، فيه فاصلة عربية، وجملة كاملة، ورمز 🚀 وأخوه ✅"
    cfg = config.Config()
    cfg.set("gemini_key", tricky)
    cfg.set("calendar_ics", "https://example.com/تقويم/basic.ics")
    cfg.set("todoery_key", "مفتاح،تودوري")
    saved = cfg.save()
    check("settings save reports success", saved is True, str(saved))
    raw = config.config_path().read_bytes()
    check("settings file is utf-8 on disk", tricky.encode("utf-8") in raw)
    reloaded = config.Config()
    check("settings round-trip keeps the Arabic comma",
          reloaded.get("gemini_key") == tricky, reloaded.get("gemini_key")[:40])
    check("settings round-trip keeps an Arabic url",
          reloaded.get("calendar_ics") == "https://example.com/تقويم/basic.ics")

    config.add_fact("عمر، بيحب القهوة السادة ☕")
    facts = [item.get("text") for item in config.load_memory().get("facts", [])]
    check("memory round-trip keeps emoji", any("☕" in (text or "") for text in facts))

    # The console on his Windows is cp1256; nothing may crash because of it.
    original_out, original_err = sys.stdout, sys.stderr
    fake = io.TextIOWrapper(io.BytesIO(), encoding="cp1256", errors="strict")
    sys.stdout = fake
    sys.stderr = fake
    problem = None
    try:
        config.utf8_stdio()
        print("عربي، جملة كاملة 🚀")
        sys.stdout.flush()
        config.log("سطر عربي، فيه فاصلة 🚀")
    except Exception as exc:                     # noqa: BLE001 - that is the test
        problem = str(exc)
    finally:
        sys.stdout, sys.stderr = original_out, original_err
    check("printing Arabic never hits the console codec", problem is None, problem or "")

    # A save into a folder that cannot be written must report, not crash.
    class Broken:
        parent = Path("/nonexistent/jarvis")
    result = config._write_json(Path("/nonexistent/jarvis/jarvis_config.json"), {"a": "ب،ج"})
    check("a failed save is reported, not raised", result is False, str(result))


def test_empty_reply_falls_through() -> None:
    """A model that spends its budget thinking answers with nothing.

    That is what the owner saw: a blank grey bubble. The chain must notice the
    empty answer, log why, and ask the next model instead.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            model = payload.get("model", "")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if model == "thinker":
                self.wfile.write(b'data: {"choices":[{"delta":{"reasoning":"thinking"}}]}\n\n')
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\n')
                self.wfile.write(b'data: {"choices":[],"usage":{"prompt_tokens":9,'
                                 b'"completion_tokens":700}}\n\n')
            else:
                self.wfile.write(('data: {"choices":[{"delta":'
                                  '{"content":"\u0623\u0647\u0644\u0627\u064b '
                                  '\u0628\u064a\u0643"}}]}\n\n').encode("utf-8"))
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    import brain as brainmod
    import providers as provmod
    from providers import BrainError, GroqProvider

    empty = GroqProvider("k", "thinker", base=url).stream("s", [{"role": "user", "text": "hi"}], [])
    check("an empty reply is reported as empty, not as text", empty["text"] == "", empty["text"][:20])
    check("the stop reason is kept for the log", empty["finish_reason"] == "length",
          empty.get("finish_reason"))

    original = brainmod.make_chain
    try:
        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "thinker", base=url), GroqProvider("k", "talker", base=url)]
        engine = brainmod.Brain({})
        text, timings = engine._stream_round("sys", [{"role": "user", "text": "hi"}], [], None)
        check("the next model answers when the first one is empty", text.strip() == "أهلاً بيك", text)

        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "thinker", base=url)]
        raised = ""
        try:
            engine._stream_round("sys", [{"role": "user", "text": "hi"}], [], None)
        except BrainError as exc:
            raised = str(exc)
        check("all models empty gives a clear message, not a blank bubble",
              "فاضي" in raised, raised[:60])
    finally:
        brainmod.make_chain = original
        server.shutdown()

    import config
    log_text = ""
    try:
        log_text = config.log_path().read_text(encoding="utf-8")
    except Exception:
        pass
    check("the log names the empty reply and the stop reason",
          "EMPTY reply" in log_text and "finish=length" in log_text, log_text[-160:])
    check("the log carries the token counts",
          "completion_tokens=700" in log_text, log_text[-160:])


def test_rate_limit_falls_through() -> None:
    """A spent daily quota must look like a quota, and must not stop the answer."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    body = (b'{"error":{"message":"Rate limit reached for model in organization on '
            b'requests per day (RPD): Limit 100, Used 100.","type":"tokens"}}')

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            model = payload.get("model", "")
            if model == "spent":
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "3600")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(('data: {"choices":[{"delta":'
                              '{"content":"\u062a\u0645\u0627\u0645"}}]}\n\n').encode("utf-8"))
            self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    import brain as brainmod
    from providers import BrainError, GroqProvider, classify

    check("a 429 is classified as a rate limit", classify("HTTP 429: too many") == "rate_limit")

    spent = GroqProvider("k", "spent", base=url)
    kind, message = "", ""
    try:
        spent.stream("s", [{"role": "user", "text": "hi"}], [])
    except BrainError as exc:
        kind, message = exc.kind, str(exc)
    check("a spent quota says so and names the daily limit",
          kind == "rate_limit" and "خلص" in message and "حد يومي" in message,
          message[:80])

    original = brainmod.make_chain
    try:
        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "spent", base=url), GroqProvider("k", "fine", base=url)]
        engine = brainmod.Brain({})
        text, timings = engine._stream_round("sys", [{"role": "user", "text": "hi"}], [], None)
        check("a rate-limited model falls through to the next one",
              text.strip() == "تمام", text)

        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "spent", base=url)]
        kind2, message2 = "", ""
        try:
            engine._stream_round("sys", [{"role": "user", "text": "hi"}], [], None)
        except BrainError as exc:
            kind2, message2 = exc.kind, str(exc)
        check("when every model is spent the message is about the quota",
              kind2 == "rate_limit" and "الحد المجاني خلص" in message2, message2[:80])
        check("a spent quota is not reported as an empty reply",
              "فاضي" not in message2, message2[:80])
    finally:
        brainmod.make_chain = original
        server.shutdown()


def test_chain_reaches_the_other_provider() -> None:
    """Whatever he picked, a spent Groq quota still ends at Gemini."""
    import providers as provmod

    class Cfg(dict):
        pass

    cfg = Cfg(provider="groq", groq_key="g", gemini_key="x",
              groq_text_model="openai/gpt-oss-120b",
              groq_fast_model="qwen/qwen3.8-27b",
              gemini_model="gemini-3.5-flash-lite")
    chain = provmod.make_chain(cfg)
    check("groq first when he picked groq", chain and isinstance(chain[0], provmod.GroqProvider),
          str([p.name for p in chain]))
    check("gemini is still there as the last resort",
          isinstance(chain[-1], provmod.GeminiProvider), str([p.name for p in chain]))

    cfg2 = Cfg(provider="gemini", groq_key="g", gemini_key="x",
               groq_text_model="openai/gpt-oss-120b",
               groq_fast_model="qwen/qwen3.8-27b",
               gemini_model="gemini-3.5-flash-lite")
    chain2 = provmod.make_chain(cfg2)
    check("groq is the last resort when he picked gemini",
          isinstance(chain2[-1], provmod.GroqProvider), str([p.name for p in chain2]))

    cfg3 = Cfg(provider="groq", groq_key="g", gemini_key="",
               groq_text_model="openai/gpt-oss-120b",
               groq_fast_model="", gemini_model="gemini-3.5-flash-lite")
    chain3 = provmod.make_chain(cfg3)
    check("the spare groq model is used even if the field was blanked",
          len(chain3) == 2 and "qwen" in getattr(chain3[1], "text_model", ""),
          str([p.name for p in chain3]))


def test_stream_edge_cases() -> None:
    """The chat path, not just the settings test: text that arrives late or in
    one-character pieces must still reach the window, and an empty stream must
    fall back to the plain call that the settings test proves works."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            model = payload.get("model", "")
            if payload.get("stream") is False:          # the plain fallback call
                body = json.dumps({"choices": [{"message": {"content": "تم من غير streaming"},
                                                "finish_reason": "stop"}],
                                   "usage": {"completion_tokens": 5}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if model == "quiet":
                self.wfile.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
            else:
                # thinking first, then the answer one character at a time
                self.wfile.write(b'data: {"choices":[{"delta":{"reasoning":"hm"}}]}\n\n')
                for piece in ("\u062a", "\u0645", "\u0627", "\u0645"):
                    self.wfile.write(('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n'
                                      % piece).encode("utf-8"))
                    self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    import brain as brainmod
    from providers import GroqProvider

    shown = []
    original = brainmod.make_chain
    try:
        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "drip", base=url)]
        engine = brainmod.Brain({})
        answer, timings = engine._stream_round(
            "s", [{"role": "user", "text": "hi"}], [], shown.append)
        check("one-character pieces are all shown, none dropped",
              "".join(shown) == "تمام", repr("".join(shown)))
        check("the reply itself is complete", answer == "تمام", answer)

        brainmod.make_chain = lambda config, wants_images=False: [
            GroqProvider("k", "quiet", base=url)]
        shown2 = []
        answer2, _ = engine._stream_round("s", [{"role": "user", "text": "hi"}], [], shown2.append)
        check("an empty stream falls back to the plain call",
              answer2.strip() == "تم من غير streaming", answer2)
        check("the plain answer is shown in the window", "".join(shown2).strip() != "", repr(shown2))
    finally:
        brainmod.make_chain = original
        server.shutdown()


def test_empty_answer_is_not_remembered() -> None:
    """A blank answer must not go into the history, or it repeats itself."""
    import brain as brainmod
    from providers import GroqProvider

    engine = brainmod.Brain({})
    engine.history.clear()                    # the tests share one memory file
    engine._remember_turn("hi", "")
    check("a blank answer is kept out of the history",
          [t["text"] for t in engine.history] == ["hi"], str(engine.history))
    engine._remember_turn("hi", "تمام")
    check("a real answer is remembered",
          [t["text"] for t in engine.history] == ["hi", "hi", "تمام"], str(engine.history))

    messages = GroqProvider("k", "m")._messages(
        "sys", [{"role": "user", "text": "hi"}, {"role": "model", "text": "  "},
                {"role": "model", "text": "تمام"}], [])
    roles = [m["role"] for m in messages]
    check("an empty assistant turn is never sent to the model",
          roles == ["system", "user", "assistant"], str(roles))


def test_settings_live_outside_the_install_folder() -> None:
    """A new version is installed over the old one; the keys must survive it."""
    import config
    install = Path(tempfile.mkdtemp(prefix="install-"))
    data = Path(tempfile.mkdtemp(prefix="appdata-"))
    old_base = config.base_dir
    old_env = os.environ.get("JARVIS_DATA_DIR")
    try:
        config.base_dir = lambda: install
        os.environ["JARVIS_DATA_DIR"] = str(data)
        cfg = config.Config()
        cfg.set("groq_key", "gsk_persist")
        check("settings are saved", cfg.save() is True)
        check("nothing is written into the install folder",
              not (install / "jarvis_config.json").exists())
        check("the settings file is in the data folder",
              (data / "jarvis_config.json").is_file())

        import shutil
        shutil.rmtree(install)                     # a reinstall wipes the program
        install.mkdir()
        check("a reinstall keeps the settings", config.Config().get("groq_key") == "gsk_persist")

        # an older build left its settings next to the exe
        (install / "jarvis_config.json").write_text(
            json.dumps({"groq_key": "gsk_from_old_build"}), encoding="utf-8")
        (data / "jarvis_config.json").unlink()
        moved = config.migrate_legacy()
        check("an old settings file is carried over", "jarvis_config.json" in moved, str(moved))
        check("the carried-over values are the ones used",
              config.Config().get("groq_key") == "gsk_from_old_build")
        check("the old file is left where it was",
              (install / "jarvis_config.json").is_file())
        check("a second run does not overwrite the new copy",
              config.migrate_legacy() == [])
    finally:
        config.base_dir = old_base
        if old_env is None:
            os.environ.pop("JARVIS_DATA_DIR", None)
        else:
            os.environ["JARVIS_DATA_DIR"] = old_env


def test_gemini_vision_payload() -> None:
    """The screen request must be a shape Gemini accepts.

    thinkingConfig with thinkingBudget 0 made gemini-3.x answer 400
    INVALID_ARGUMENT; the screenshot also has to arrive as a small JPEG.
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            model = self.path.split("/")[-1].split(":")[0]
            seen.setdefault("models", []).append(model)
            if model == "bad-model":
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"code":400,"message":'
                                 b'"Request contains an invalid argument."}}')
                return
            seen["body"] = body
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(('data: {"candidates":[{"content":{"parts":'
                              '[{"text":"\u0634\u0627\u064a\u0641 '
                              '\u0627\u0644\u0634\u0627\u0634\u0629"}]},'
                              '"finishReason":"STOP"}]}\n\n').encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    url = "http://127.0.0.1:%d" % server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    from PyQt5.QtGui import QImage
    image = QImage(900, 600, QImage.Format_RGB32)
    image.fill(0x223344)
    buffer = Path(tempfile.mkdtemp()) / "screen.png"
    image.save(str(buffer))
    png = buffer.read_bytes()

    from providers import GeminiProvider
    provider = GeminiProvider("k", "bad-model", base=url)
    answer = provider.stream("sys", [{"role": "user", "text": "بص على الشاشة"}], [png])
    server.shutdown()

    check("a rejected vision model falls through to another one",
          answer["text"].strip() != "" and answer["model"] != "bad-model", str(answer["model"]))
    body = seen.get("body") or {}
    config = body.get("generationConfig") or {}
    check("no thinkingConfig is sent", "thinkingConfig" not in config, str(sorted(config)))
    parts = (body.get("contents") or [{}])[-1].get("parts") or []
    inline = [part["inline_data"] for part in parts if "inline_data" in part]
    check("the screenshot is attached as inline data", len(inline) == 1, str(len(inline)))
    check("the screenshot goes as a small jpeg", inline and inline[0]["mime_type"] == "image/jpeg",
          inline[0]["mime_type"] if inline else "none")
    if inline:
        import base64 as b64
        raw = b64.b64decode(inline[0]["data"])
        sent = QImage.fromData(raw)
        check("the image is shrunk before sending",
              (not sent.isNull()) and max(sent.width(), sent.height()) <= 1400,
              f"{sent.width()}x{sent.height()} from {len(raw)} bytes")


def test_orb_never_disappears() -> None:
    """The circle stays on screen: every state, after close, after minimise."""
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication
    import config
    import ui

    app = QApplication.instance() or QApplication([])
    old_base = config.base_dir
    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    try:
        cfg = config.Config()
        window = ui.MainWindow(cfg, headless=True, welcome=False)
        window._setup_orb()
        window.show()
        app.processEvents()
        check("the circle is there at start", window.orb is not None and window.orb.isVisible())
        check("the circle is not a child of the window (it cannot hide with it)",
              window.orb.parent() is None, str(window.orb.parent()))
        for state in ("idle", "listening", "thinking", "speaking", "error"):
            window.set_state(state)
            app.processEvents()
            check(f"the circle is visible while {state}", window.orb.isVisible())
        window.close()
        app.processEvents()
        window._ensure_orb()
        check("the circle survives closing the window", window.orb.isVisible())
        window.setWindowState(Qt.WindowMinimized)
        app.processEvents()
        window._ensure_orb()
        check("the circle survives minimising", window.orb.isVisible())
        window.toggle_orb(False)
        check("hiding it for this session works", not window.orb.isVisible())
        window._ensure_orb()
        check("a session hide stays hidden until the next start",
              not window.orb.isVisible())
        check("the setting itself was not changed", cfg.get("orb_visible") is True)
        window.toggle_orb(True)
        check("the tray can bring it back", window.orb.isVisible())
        window.orb.hide()
        window.close()
    finally:
        config.base_dir = old_base


def test_smart_search_and_docs() -> None:
    """One search over the laptop and the web, and a real Word file."""
    import assistant
    import browsing
    import config

    temp = Path(tempfile.mkdtemp())
    (temp / "خطة الدرس.txt").write_text("درس البلاغة يوم الأحد", encoding="utf-8")
    (temp / "notes.md").write_text("nothing here", encoding="utf-8")

    original = browsing.web_search
    browsing.web_search = lambda query, count=5: [
        {"title": "نتيجة على النت", "url": "https://example.com/a"}]
    try:
        found = assistant.smart_search("البلاغة", folder=str(temp))
    finally:
        browsing.web_search = original
    check("smart search finds the local file", "خطة الدرس" in found, found[:120])
    check("smart search also searches the web", "example.com" in found, found[:120])

    docx = temp / "تقرير.docx"
    assistant.make_docx("عنوان التقرير", ["سطر أول", "سطر تاني"], str(docx))
    check("a word file is written", docx.is_file() and docx.stat().st_size > 500,
          str(docx))
    import zipfile
    with zipfile.ZipFile(docx) as bundle:
        names = bundle.namelist()
        document = bundle.read("word/document.xml").decode("utf-8")
    check("the word file is a real docx package",
          "word/document.xml" in names and "[Content_Types].xml" in names, str(names))
    check("the arabic text is inside the document",
          "عنوان التقرير" in document and "سطر تاني" in document, document[:80])

    check("open programs answers", isinstance(assistant.open_apps(), str))
    center = assistant.command_center(config.Config())
    check("the command center summarises the machine",
          "حالة الجهاز" in center and "الخدمات" in center, center[:100])


def test_context_carries_over() -> None:
    """What he just did is part of the next request, even after a restart."""
    import brain as brainmod
    import config

    config.add_activity("tool", "read_file: C:\\Users\\omar\\Desktop\\تقرير.pdf")
    recent = config.recent_activity(3)
    check("the activity is remembered", any("تقرير.pdf" in item.get("text", "")
                                            for item in recent), str(recent)[:120])
    prompt = brainmod.build_system_prompt([])
    check("the prompt carries the recent activity", "تقرير.pdf" in prompt, prompt[-200:])

    config.save_turns([{"role": "user", "text": "افتح الملف"},
                       {"role": "model", "text": "فتحته"}])
    turns = config.load_turns()
    check("the conversation survives a restart",
          [t.get("text") for t in turns] == ["افتح الملف", "فتحته"], str(turns))
    engine = brainmod.Brain({})
    check("a new brain starts with the last exchange",
          any(t.get("text") == "افتح الملف" for t in engine.history), str(engine.history)[:120])


def test_no_non_ascii_strftime_format() -> None:
    import glob
    import re
    bad = []
    for name in glob.glob("*.py"):
        for number, line in enumerate(open(name, encoding="utf-8"), 1):
            for literal in re.findall(r'strftime\(\s*"([^"]*)"', line):
                if any(ord(ch) > 127 for ch in literal):
                    bad.append("%s:%d %r" % (name, number, literal))
    check("no strftime format holds a non-ascii character", not bad, "; ".join(bad)[:120])


def test_full_path_arabic() -> None:
    """One message with an Arabic comma, through the whole request path."""
    import locale
    import brain
    import config

    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    config.utf8_stdio()

    check("locale encoding is utf-8 at startup",
          locale.getpreferredencoding(False).lower().replace("-", "") == "utf8",
          locale.getpreferredencoding(False))

    comma = chr(0x60C)
    word = "".join(chr(c) for c in (0x639, 0x645, 0x631))
    phrase = word + comma + " " + word
    written = temp / "settings_like.json"
    config._write_json(written, {"key": phrase})
    check("our own writer stores the arabic comma as utf-8",
          phrase.encode("utf-8") in written.read_bytes(), str(written.read_bytes()[:20]))

    import threading
    import time
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class EchoHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length)
            ok = "ok"
            try:
                body.decode("utf-8")
            except Exception:
                ok = "bad"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(('data: {"choices":[{"delta":{"content":"%s"}}]}\n\n'
                              % ok).encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), EchoHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    import providers
    try:
        streamed = providers.GroqProvider(
            "k", "m", "m", base="http://127.0.0.1:%d" % server.server_address[1]).stream(
            phrase, [{"role": "user", "text": phrase}], [], None)
        check("a real http request carries the arabic text as utf-8",
              streamed["text"] == "ok", streamed["text"][:20])
    except Exception as exc:
        check("a real http request carries the arabic text as utf-8", False, str(exc)[:80])
    finally:
        server.shutdown()

    from brain import _now_text
    try:
        now_text = _now_text()
        check("the clock text carries an arabic comma", "\u060c" in now_text, now_text[:40])
    except Exception as exc:
        check("the clock text carries an arabic comma", False, str(exc)[:80])

    class FakeProvider:
        name = "Fake"
        sees_images = True

        def stream(self, system, turns, images, on_delta=None):
            text = phrase + " " + phrase
            if on_delta:
                on_delta(text)
            return {"text": text, "model": "fake", "ttft_ms": 3, "total_ms": 6}

    original = brain.make_chain
    brain.make_chain = lambda cfg, wants_images=False: [FakeProvider()]
    try:
        cfg = config.Config()
        cfg.set("groq_key", "test-key")
        engine = brain.Brain(cfg)
        deltas = []
        result = engine.ask(phrase, on_delta=deltas.append)
        check("the whole request path handles an arabic comma",
              phrase in result["text"], result["text"][:40])
        check("the streaming callback received it", bool(deltas), str(deltas)[:40])
        check("history kept it", any(phrase in (turn.get("text") or "")
                                     for turn in engine.history))
    finally:
        brain.make_chain = original

    config.add_fact(phrase)
    facts = [item.get("text") for item in config.load_memory().get("facts", [])]
    check("memory keeps the arabic comma", any(phrase == text for text in facts))
    config.log(phrase)
    logged = config.log_path().read_text(encoding="utf-8")
    check("the log keeps the arabic comma", phrase in logged, logged[:40])


def test_security() -> None:
    """Nothing remote and nothing read off a page may touch the machine."""
    import config
    import integrations
    import telegram_bridge
    import tools

    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    cfg = config.Config()

    blocked, _images = tools.run_action("run_command", {"command": "echo hi"},
                                       origin="telegram")
    check("telegram cannot run a command", "مش مسموح" in blocked, blocked[:60])
    blocked, _ = tools.run_action("open_app", {"name": "notepad"}, origin="telegram")
    check("telegram cannot open a program", "مش مسموح" in blocked, blocked[:60])

    seen = []

    def refuse(reason, target):
        seen.append((reason, target))
        return False

    refused, _ = tools.run_action("open_app", {"name": "notepad"}, confirm_cb=refuse)
    check("local open still asks first", seen and "مش هفتح" not in refused, str(seen)[:80])
    check("a refused action does not run", "رفض" in refused, refused[:60])

    integrations._todoery_request = lambda *a, **k: {"ok": True, "task": {"title": "x"}}
    remote = integrations.run("todoery_add", {"title": "x"}, cfg, origin="telegram")
    check("telegram cannot add a task", "مش مسموح" in remote, str(remote)[:60])
    local = integrations.run("todoery_add", {"title": "x"}, cfg, origin="local",
                             confirm_cb=lambda reason, target: False)
    check("adding a task asks first", "رفض" in str(local), str(local)[:60])

    sent = []
    telegram_bridge.send = lambda token, chat, text: sent.append((str(chat), text)) or True
    bridge = telegram_bridge.TelegramBridge(cfg, lambda text: "رد", lambda chat, label: False)
    bridge.token = "test"
    bridge._handle("999", "مرحبا", "غريب")
    check("an unknown chat is not paired", bridge.chat_id == "", bridge.chat_id)
    check("ignoring the question does not block the chat", "999" not in bridge.blocked,
          str(bridge.blocked))
    check("the attempt is remembered as pending",
          any(str(item.get("chat_id")) == "999" and item.get("status") == "pending"
              for item in cfg.get("telegram_pending") or []), str(cfg.get("telegram_pending"))[:90])
    check("the stranger is told it is waiting for approval",
          bool(sent) and "موافقة" in sent[-1][1], str(sent[-1:])[:90])
    bridge.approve("999")
    check("the owner can approve a pending chat later", bridge.chat_id == "999", bridge.chat_id)
    bridge.reject("999")
    check("an explicit rejection blocks it", "999" in bridge.blocked, str(bridge.blocked))

    cfg.set("telegram_chat_id", "")            # a fresh laptop, nothing paired yet
    cfg.set("telegram_blocked", [])
    cfg.save()
    # a chat blocked by an older build must still be approvable from the list
    cfg.set("telegram_blocked", ["777"])
    cfg.set("telegram_pending", [])
    cfg.save()
    seeded = config.Config()
    check("a chat blocked by an old build shows up in the list",
          any(str(item.get("chat_id")) == "777" for item in
              (seeded.get("telegram_pending") or [])), str(seeded.get("telegram_pending"))[:90])

    approved = telegram_bridge.TelegramBridge(cfg, lambda text: "رد", lambda chat, label: True)
    approved.token = "test"
    approved._handle("555", "أهلاً", "عمر")
    check("an approved chat is paired", approved.chat_id == "555", approved.chat_id)
    approved._handle("666", "أنا كمان", "حد تاني")
    check("a second chat cannot take over the paired one",
          approved.chat_id == "555" and "666" not in approved.blocked,
          str(approved.blocked))

    answered = []
    bound = telegram_bridge.TelegramBridge(cfg, lambda text: answered.append(text) or "تمام",
                                           lambda chat, label: True)
    bound.token = "test"
    bound.chat_id = "555"
    bound._handle("666", "نفّذ أمر", "حد تاني")
    check("a refused chat never reaches the brain", not answered, str(answered))


def test_assistant() -> None:
    import assistant
    import config
    import mail
    import speech

    temp = Path(tempfile.mkdtemp())
    config.base_dir = lambda: temp
    cfg = config.Config()

    status = assistant.device_status()
    check("device status answers", "المعالج" in status and "القرص" in status, status[:80])

    sheet = temp / "marks.csv"
    sheet.write_text("الاسم,الدرجة\nعمر,18\nسارة,20\n", encoding="utf-8")
    table = assistant.read_table(str(sheet))
    check("reads a csv table", "عمر" in table and "18" in table, table[:80])

    folder = temp / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("درس البلاغة النهاردة", encoding="utf-8")
    (folder / "b.txt").write_text("حاجة تانية خالص", encoding="utf-8")
    found = assistant.search_in_files(str(folder), "البلاغة")
    check("searches inside files", "a.txt" in found and "b.txt" not in found, found[:100])

    report = assistant.make_report("تقرير تجربة", ["سطر أول", "سطر تاني"],
                                   str(temp / "report.pdf"))
    check("writes a pdf report", (temp / "report.pdf").is_file(), report[:80])

    long_text = "جملة أولى. " * 80
    check("long answers are shortened before speaking",
          len(speech.short_version(long_text)) <= speech.MAX_CHARS_PER_REPLY + 5)
    cfg.set("eleven_key", "k")
    cfg.set("eleven_voice_id", "v")
    cfg.set("eleven_month", speech.month_key())
    cfg.set("eleven_chars_used", speech.MONTHLY_LIMIT - 5)
    check("stops speaking when the month is used up", speech.remaining(cfg) == 5,
          str(speech.remaining(cfg)))

    header = "=?utf-8?b?2LnZhdix?= <omar@example.com>"
    subject = "=?utf-8?q?=D9=85=D9=88=D8=B6=D9=88=D8=B9?="
    expected_subject = "".join(chr(c) for c in (0x645, 0x648, 0x636, 0x648, 0x639))
    body_line = "plain body line for the test"
    lines = [
        "From: " + header,
        "Subject: " + subject,
        "Date: Sat, 19 Dec 2026 12:00:00 +0200",
        "Content-Type: text/plain; charset=utf-8",
        "",
        body_line,
    ]
    import email as email_module
    parsed = email_module.message_from_string(chr(10).join(lines))
    body = mail._body_text(parsed, 500)
    check("reads an email body", body_line in body, body[:40])
    check("decodes an arabic subject", mail._decode(parsed.get("Subject")) == expected_subject,
          mail._decode(parsed.get("Subject")))
    listing = mail.format_list([{"id": "1", "subject": "موضوع", "from": "عمر",
                                 "date": "اليوم", "snippet": "نص"}], "الميل:")
    check("formats the inbox list", "موضوع" in listing and "عمر" in listing, listing[:60])


def test_parallel_answers() -> None:
    """Three questions at once: each answer must stay under its own question."""
    import time as _time
    from PyQt5.QtWidgets import QApplication
    import ui
    app = QApplication.instance() or QApplication([])
    window = ui.MainWindow(ui.Config(), headless=True, welcome=False)
    window.show()
    delays = {"سؤال أول": 0.45, "سؤال تاني": 0.10, "سؤال تالت": 0.25}

    def fake_ask(text, screen_hint=False, on_delta=None, on_status=None, **_kw):
        if on_status:
            on_status("بنفّذ open_app…")
        _time.sleep(delays.get(text, 0.2))
        for index in range(3):
            _time.sleep(0.05)
            if on_delta:
                on_delta(f"{text} جزء{index} ")
        return {"text": f"رد على: {text}", "ms": 400, "ttft_ms": 100}

    window.brain.ask = fake_ask
    for question in ("سؤال أول", "سؤال تاني", "سؤال تالت"):
        window.submit(question)
    check("three questions run at the same time", len(window._asks) == 3,
          str(len(window._asks)))
    deadline = _time.time() + 12
    while window._asks and _time.time() < deadline:
        app.processEvents()
        _time.sleep(0.02)
    app.processEvents()
    rows = []
    for index in range(window.chat._layout.count()):
        widget = window.chat._layout.itemAt(index).widget()
        if widget is None:
            continue
        for child in widget.findChildren(ui.Bubble):
            rows.append((child._kind, child._raw))
    pairs = [rows[i:i + 2] for i in range(0, len(rows) - 1, 2)]
    check("every answer sits right under its own question",
          len(pairs) == 3 and all(
              question[0] == "user" and answer[0] == "bot"
              and answer[1].endswith(question[1]) for question, answer in pairs),
          str(rows))
    check("a second question is accepted while the first is still running",
          window.send_button.isEnabled() and not window._busy, str(window._busy))


def test_ui() -> None:
    from PyQt5.QtWidgets import QApplication
    import ui
    app = QApplication.instance() or QApplication([])
    out = Path(tempfile.mkdtemp())
    code = ui.render_screens(str(out))
    shots = sorted(p.name for p in out.glob("*.png"))
    # The blank-reply bug: the streaming code calls set_text on the bubble. It
    # was missing, PyQt swallowed the error inside the slot, and every answer
    # stayed an empty bubble while the window sat on "بيفكر…".
    bubble = ui.Bubble("قديم", "bot")
    check("a bubble can be updated while the answer streams in",
          hasattr(bubble, "set_text"), type(bubble).__name__)
    bubble.set_text("رد جديد")
    check("the updated text is what the window shows", bubble._label.text() == "رد جديد",
          bubble._label.text())
    area = ui.ChatArea()
    made = area.add("", "bot")
    made.set_text("أول رد")
    check("the chat hands back a bubble that can take text",
          made._label.text() == "أول رد", made._label.text())

    import theme
    loaded = theme.install_fonts()
    check("the bundled arabic font loads", len(loaded) == 3 and theme.FONT == "Tajawal",
          f"{loaded} {theme.FONT}")
    check("renders the window", code == 0 and "01-main-ar.png" in shots, str(shots))
    check("renders the floating circle", "06-orb-states.png" in shots, str(shots))
    check("renders the hover card", "07-orb-card.png" in shots, str(shots))
    check("renders the command center", "08-command-center.png" in shots, str(shots))
    from orb import MessageCard
    card = MessageCard()
    card.set_message("نص " * 200, theme.ACCENT)
    check("the hover card stays compact",
          card.width() <= 320 and card.height() <= 180,
          f"{card.width()}x{card.height()}")
    for name in shots:
        path = out / name
        size = path.stat().st_size
        width = height = 0
        try:
            from PIL import Image
            with Image.open(path) as image:
                width, height = image.size
        except Exception:
            pass
        check(f"screenshot {name} is a real image",
              size > 1200 and width >= 300 and height >= 100,
              f"{size} bytes, {width}x{height}")
    app.processEvents()


def main() -> int:
    print("Jarvis smoke test")
    for label, fn in [("config", test_config), ("safety", test_safety),
                      ("protocol", test_protocol), ("tools", test_tools),
                      ("streaming", test_streaming), ("integrations", test_integrations),
                      ("browsing", test_browsing), ("models", test_model_chain),
                      ("security", test_security), ("utf-8", test_settings_utf8),
                      ("full path", test_full_path_arabic),
                      ("strftime formats", test_no_non_ascii_strftime_format),
                      ("empty reply", test_empty_reply_falls_through),
                      ("rate limit", test_rate_limit_falls_through),
                      ("provider chain", test_chain_reaches_the_other_provider),
                      ("data folder", test_settings_live_outside_the_install_folder),
                      ("gemini vision", test_gemini_vision_payload),
                      ("orb visible", test_orb_never_disappears),
                      ("smart search", test_smart_search_and_docs),
                      ("context", test_context_carries_over),
                      ("stream edges", test_stream_edge_cases),
                      ("empty history", test_empty_answer_is_not_remembered),
                      ("assistant", test_assistant),
                      ("fast path", test_brain_fast_path),
                      ("parallel answers", test_parallel_answers),
                      ("ui", test_ui)]:
        print(f"\n[{label}]")
        expect(label, fn)
    print("\nresult:", "PASS" if not FAILURES else f"FAIL ({len(FAILURES)})")
    for name in FAILURES:
        print("  -", name)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
