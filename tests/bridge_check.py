"""Headless test for bridge.py against a local fake of the Jarvis server."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import bridge as bridge_module

seen = {"device": [], "turns": [], "desk_done": [], "claimed": 0}
cloud_turns = [
    {"id": "a", "role": "user", "text": "من الموبايل: افتح كروم", "src": "cloud", "ts": 1000},
    {"id": "b", "role": "user", "text": "ده من اللاب", "src": "pc", "ts": 1001},
    {"id": "c", "role": "assistant", "text": "رد السيرفر", "src": "cloud", "ts": 1002},
]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/sync/log"):
            assert self.headers.get("x-agent-key") == "secret", "agent key missing"
            return self._json({"turns": cloud_turns, "now": 5000})
        return self._json({"error": "nope"}, 404)

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("x-agent-key") != "secret":
            return self._json({"error": "bad agent key"}, 403)
        if self.path == "/api/device":
            seen["device"].append(body)
            return self._json({"ok": True})
        if self.path == "/api/sync/turn":
            seen["turns"].append(body)
            return self._json({"ok": True, "count": 1})
        if self.path == "/api/desk/claim":
            seen["claimed"] += 1
            if seen["claimed"] == 1:
                return self._json({"job": {"id": "d1", "action": "open_app", "target": "chrome"}})
            return self._json({"job": None})
        if self.path == "/api/desk/done":
            seen["desk_done"].append(body)
            return self._json({"ok": True})
        return self._json({"error": "nope"}, 404)


class Cfg:
    def __init__(self, values):
        self.values = values

    def get(self, name, default=None):
        return self.values.get(name, default)


def main():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    calls = []
    got_turns = []

    def fake_tool(name, args):
        calls.append((name, args))
        return ("فتحت chrome.", [])

    cfg = Cfg({"bridge_enabled": True, "bridge_url": f"http://127.0.0.1:{port}", "bridge_key": "secret"})
    b = bridge_module.Bridge(cfg, run_tool=fake_tool, on_turn=lambda r, t: got_turns.append((r, t)),
                             log=lambda m: print("LOG:", m))

    print("enabled:", b.enabled)
    assert b.enabled, "bridge should be enabled with a key"

    b.push_status()
    assert seen["device"], "status was not pushed"
    d = seen["device"][-1]
    print("status pushed:", {k: d.get(k) for k in ("cpu", "ram", "disk", "name")})
    assert all(k in d for k in ("cpu", "ram", "disk", "name"))

    b._claim_desk()
    time.sleep(0.2)
    print("tool calls:", calls)
    print("desk done:", seen["desk_done"])
    assert calls and calls[0][0] == "open_app", "the phone command did not run"
    assert seen["desk_done"] and seen["desk_done"][0]["ok"] is True, "result was not reported"
    assert seen["desk_done"][0]["id"] == "d1"

    b.pull_turns()
    print("turns delivered to the UI:", got_turns)
    assert got_turns == [("user", "من الموبايل: افتح كروم"), ("assistant", "رد السيرفر")], "sync pulled the wrong lines"
    assert b._since == 1002

    b.push_turn("user", "سؤال من اللاب")
    time.sleep(0.4)
    print("pushed turns:", seen["turns"])
    assert seen["turns"] and seen["turns"][0]["text"] == "سؤال من اللاب"
    assert seen["turns"][0]["src"] == "pc"

    # a wrong key must fail quietly, not crash
    bad = bridge_module.Bridge(Cfg({"bridge_enabled": True, "bridge_url": f"http://127.0.0.1:{port}", "bridge_key": "wrong"}),
                               run_tool=fake_tool, log=lambda m: print("LOG(bad):", m))
    print("bad key status:", bad._request("/api/device", {"cpu": 1}))

    print("ALL BRIDGE CHECKS PASSED")


if __name__ == "__main__":
    main()
