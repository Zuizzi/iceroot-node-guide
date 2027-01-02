"""The version from Google Play leaves its updates to Google Play."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402


class Host:
    def __init__(self, store):
        self.store = lambda: store

    def version(self):
        return "2.7.0"

    def seal(self, text):
        return text

    unseal = seal

    def nothing(self, *_a):
        pass

    notify = work = watch = nothing


class Store(unittest.TestCase):
    def look(self, store):
        self.addCleanup(mock.patch.dict(os.environ).stop)
        mock.patch.dict(os.environ).start()
        c = core.Core(tempfile.mkdtemp(), Host(store))
        new = {"tag": "v9.0.0", "version": "9.0.0", "url": "https://github.com/Zuizzi/slotwatch/releases/tag/v9.0.0",
               "assets": {core.upd.APK: "x"}}
        with mock.patch.object(core.upd, "latest", return_value=new) as latest:
            c._look_for_updates(True)
        c.api_update() if store else None
        return latest.called, c.state("settings")

    def test_google_play_updates_its_own_version(self):
        asked, s = self.look(True)
        self.assertEqual((asked, s["update"], s["store"]), (False, "", True))

    def test_the_version_from_github_updates_itself(self):
        asked, s = self.look(False)
        self.assertEqual((asked, s["update"], s["store"]), (True, "9.0.0", False))


if __name__ == "__main__":
    unittest.main()
