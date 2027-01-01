"""Slotwatch on a PC - hands the screens (ui/ and the web dashboard) to the app's window, and its calls to core.py.

It listens on this PC only. Every call needs the key that the window got in its address, so another program, another user or
a web page in a browser can read nothing but the public page files. android/dev/serve.py uses the same server.
"""
import hmac
import json
import secrets
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import node_ops as ops

PORT = 47668            # kept the same where possible: the Live view remembers its stars by address
MAX_BODY = 8_000_000


def dashboard():
    """The folder of the web dashboard: inside the packaged app, beside the source, or in the repository."""
    return next((d for d in (ops.HERE / "slotwatch", ops.HERE.parent / "dashboard") if d.is_dir()), ops.HERE / "slotwatch")


def live_page():
    """dashboard/index.html with the app's own fonts (the same change as slotwatchAssets in android/app/build.gradle.kts)."""
    lines = (dashboard() / "index.html").read_text("utf-8").splitlines(True)
    return "".join('<link rel="stylesheet" href="../ui/frame.css">\n' if "googleapis.com/css" in ln else ln
                   for ln in lines if 'rel="preconnect"' not in ln).encode()


class Server(ThreadingHTTPServer):
    """call(name, json text) answers the page's calls with JSON text. native(name, list) does what the window has to do."""
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, call, native=None, port=PORT, key=None):
        self.call, self.native = call, native or (lambda name, args: None)
        self.key = secrets.token_urlsafe(32) if key is None else key
        self.files, self.heard = {}, time.time()
        try:
            super().__init__(("127.0.0.1", port), Page)
        except OSError:
            super().__init__(("127.0.0.1", 0), Page)
        self.hosts = {f"{h}:{self.server_port}" for h in ("127.0.0.1", "localhost")}

    def start(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def url(self, page="index.html"):
        return f"http://127.0.0.1:{self.server_port}/ui/{page}#{self.key}"

    def offer(self, path, name):
        """A file for one download. It is removed when it was read."""
        no = secrets.token_urlsafe(24)
        self.files[no] = Path(path), name
        return f"/file/{no}"


class Page(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    extensions_map = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                      ".ttf": "font/ttf", "": "application/octet-stream"}      # Windows' own list can be wrong

    def translate_path(self, path):
        top, _, rest = super().translate_path(path)[len(self.directory):].replace("\\", "/").lstrip("/").partition("/")
        root = {"ui": ops.HERE / "ui", "slotwatch": dashboard()}.get(top)
        return str(root / rest) if root and rest else str(ops.HERE / "ui" / "none")

    def _send(self, data, kind, code=200, **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        super().end_headers()

    def _ours(self):
        """A web page that points its own name at this PC gets nothing."""
        if self.headers.get("Host", "") in self.server.hosts:
            return True
        self.close_connection = True
        self.send_error(403)
        return False

    def do_GET(self):
        if not self._ours():
            return None
        path = urlsplit(self.path).path
        if path == "/slotwatch/index.html":
            return self._send(live_page(), self.extensions_map[".html"])
        if path.startswith("/file/"):
            f, name = self.server.files.pop(path[6:], (None, ""))
            if not f or not f.is_file():
                return self.send_error(404)
            data = f.read_bytes()
            f.unlink(missing_ok=True)
            return self._send(data, "application/octet-stream", Content_Disposition=f'attachment; filename="{name}"')
        if path == "/":
            self.path = "/ui/index.html"
        return super().do_GET()

    def list_directory(self, _path):
        self.send_error(404)

    def do_POST(self):
        if not self._ours():
            return None
        size = int(self.headers.get("Content-Length") or 0)
        if size > MAX_BODY or not hmac.compare_digest(self.headers.get("X-Key", ""), self.server.key):
            self.close_connection = True
            return self.send_error(403)
        body, (_, what, name) = self.rfile.read(size).decode(), (self.path.split("/", 2) + [""])[:3]
        self.server.heard = time.time()
        if what == "call":
            return self._send(self.server.call(name, body).encode(), "application/json")
        if what == "native":
            try:
                got = self.server.native(name, json.loads(body))
            except Exception as e:  # noqa: BLE001 - said on the page
                got = {"error": str(e) or e.__class__.__name__}
            return self._send(json.dumps(got or {}).encode(), "application/json")
        return self.send_error(404)

    def log_message(self, *_a):
        pass


def private_copy(data):
    """A file that the page handed over, in a folder that only this user can read."""
    f = tempfile.NamedTemporaryFile(prefix="picked", dir=ops.app_dir(), delete=False)
    with f:
        f.write(data)
    return f.name
