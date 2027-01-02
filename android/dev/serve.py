"""The app's screens in a normal browser, with the real core.py behind them. For development and test/ui.js only.

python dev/serve.py FOLDER [PORT [RELEASE]]: FOLDER keeps the settings, RELEASE (v0.2.1-testnet.1) stands in for
GitHub's newest heartwood release. Needs paramiko; Android's own parts are stand-ins that
print what they would do. It listens on 127.0.0.1 only and has no password: do not use it with real servers.
"""
import base64
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool")]
import node_ops as ops  # noqa: E402
import core  # noqa: E402
import node_web as web  # noqa: E402


class Host:
    """What App.kt offers to core.py."""

    def __init__(self):
        self.calls = []

    def _note(self, *a):
        self.calls.append(a)
        print("host:", *a, flush=True)

    def version(self):
        return re.search(r'^VERSION = "(.*)"$', (ROOT / "tool/iceroot_node_tool.pyw").read_text("utf-8"), re.M).group(1)

    def store(self):
        return os.environ.get("STORE") == "play"      # STORE=play: as the version from Google Play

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

    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
    server = web.Server(c.call, port=port, key="")
    print(json.dumps({"url": server.url()}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
