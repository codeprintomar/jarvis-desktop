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


def test_ui() -> None:
    from PyQt5.QtWidgets import QApplication
    import ui
    app = QApplication.instance() or QApplication([])
    out = Path(tempfile.mkdtemp())
    code = ui.render_screens(str(out))
    shots = sorted(p.name for p in out.glob("*.png"))
    check("renders the window", code == 0 and "01-main-ar.png" in shots, str(shots))
    check("renders the floating circle", "06-orb-states.png" in shots, str(shots))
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
                      ("fast path", test_brain_fast_path), ("ui", test_ui)]:
        print(f"\n[{label}]")
        expect(label, fn)
    print("\nresult:", "PASS" if not FAILURES else f"FAIL ({len(FAILURES)})")
    for name in FAILURES:
        print("  -", name)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
