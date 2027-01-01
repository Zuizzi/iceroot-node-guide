"""The repository can get another name: installed versions still find their updates and the web pages."""
import http.server
import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_update as upd  # noqa: E402


class Renamed(http.server.BaseHTTPRequestHandler):
    """Answers like GitHub after a rename: 301 to an address with the repository's number."""
    def log_message(self, *_a):
        pass

    def do_GET(self):
        if self.path.startswith("/repos/"):
            self.send_response(301)
            self.send_header("Location", "/repositories/1/releases/latest")
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"tag_name": "v9.0.0", "html_url": "https://github.com/Zuizzi/other.name/releases/tag/v9.0.0"}).encode())


class Rename(unittest.TestCase):
    def test_the_release_and_the_pages_are_found(self):
        s = http.server.HTTPServer(("127.0.0.1", 0), Renamed)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()

        def opener(req, timeout):
            self.assertIn(upd.REPO, req.full_url)
            return urllib.request.urlopen(f"http://127.0.0.1:{s.server_port}/repos/x", timeout=timeout)
        rel = upd.latest(opener)
        self.assertEqual(rel["version"], "9.0.0")
        self.assertEqual(upd.site(rel["url"]), "https://zuizzi.github.io/other.name/")

    def test_without_a_release_the_known_name_is_used(self):
        self.assertEqual(upd.site(), f"https://zuizzi.github.io/{upd.REPO.split('/')[1]}/")


if __name__ == "__main__":
    unittest.main()
