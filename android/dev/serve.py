"""The app's screens in a normal browser, with the real core.py behind them. For development and test/ui.js only.

python dev/serve.py FOLDER [PORT [RELEASE]]: FOLDER keeps the settings, RELEASE (v0.2.1-testnet.1) stands in for
GitHub's newest heartwood release. Needs paramiko; Android's own parts are stand-ins that
print what they would do. It listens on 127.0.0.1 only and has no password: do not use it with real servers.
"""
import base64
import json
import re
import sys
import tempfile
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool")]          # its node_ssh.py (paramiko) is found before the app's
sys.path.append(str(ROOT / "android/app/src/main/python"))
import node_ops as ops  # noqa: E402
import core  # noqa: E402


class Shell:
    def __init__(self, chan):
        self.c = chan

    def read(self, ms):
        end = time.time() + ms / 1000
        while not self.c.recv_ready():
            if self.c.closed or self.c.eof_received:
                return None
            if time.time() > end:
                return b""
            time.sleep(.01)
        return self.c.recv(65536)

    def write(self, data):
        self.c.sendall(data)

    def resize(self, cols, rows):
        self.c.resize_pty(cols, rows)

    def close(self):
        self.c.close()


ops.Node.shell = lambda self, cols, rows: Shell(self.client.invoke_shell("xterm-256color", cols, rows))


class Host:
    """What App.kt offers to core.py."""

    def __init__(self):
        self.calls = []

    def _note(self, *a):
        self.calls.append(a)
        print("host:", *a, flush=True)

    def version(self):
        return re.search(r'^VERSION = "(.*)"$', (ROOT / "tool/iceroot_node_tool.pyw").read_text("utf-8"), re.M).group(1)

    def seal(self, text):
        return "sealed:" + base64.b64encode(text.encode()).decode()

    def unseal(self, text):
        return base64.b64decode(text.removeprefix("sealed:")).decode()

    def notify(self, level, title, text):
        self._note("notify", level, title, text)

    def work(self, label):
        self._note("work", label)

    def watch(self, on, minutes, checks):
        self._note("watch", on, minutes, checks)


def main():
    tempfile.tempdir = None
    if len(sys.argv) > 3:
        tag = sys.argv[3]
        ops.latest_release = lambda *_a, **_k: {"tag": tag, "version": tag.lstrip("v"), "name": tag, "url": "",
                                                "published": "2026-12-23"}
    c = core.Core(sys.argv[1], Host())
    c.start()
    c.set_visible(True)

    class Page(SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=str(ROOT / "android/app/src/main/assets/ui"))

        def translate_path(self, path):
            path = path.split("?")[0]
            if path.startswith("/slotwatch/"):
                return str(ROOT / "dashboard" / Path(path).name)
            return super().translate_path(path.removeprefix("/ui"))

        def do_GET(self):
            if self.path.split("?")[0] != "/slotwatch/index.html":
                return super().do_GET()
            # the same change as slotwatchAssets in app/build.gradle.kts
            lines = (ROOT / "dashboard/index.html").read_text("utf-8").splitlines(True)
            out = "".join('<link rel="stylesheet" href="../ui/frame.css">\n' if "googleapis.com/css" in ln else ln
                          for ln in lines if 'rel="preconnect"' not in ln).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(out)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            out = c.call(self.path.removeprefix("/call/"), body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *_a):
            pass
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
    print(json.dumps({"url": f"http://127.0.0.1:{port}/"}), flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Page).serve_forever()


if __name__ == "__main__":
    main()
