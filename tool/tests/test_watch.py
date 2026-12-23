"""History cache, checks side by side and the news about a release. Run from tool/: python -m unittest discover tests"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_watch as watch  # noqa: E402

NODE = {"host": "192.0.2.1", "port": 22, "user": "node", "watch": True, "role": "relay"}
UP = {"active": "active", "api_ok": True, "synced": True, "height": 100, "netheight": "100", "peers": "8 of 8 peers",
      "disk": "18"}


class Local(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.dir.name
        self.addCleanup(lambda: os.environ.pop("APPDATA") if old is None else os.environ.update(APPDATA=old))


class History(Local):
    def test_new_checks_are_added_to_what_is_known(self):
        now = int(time.time())
        watch.record(NODE, UP, now - 600)
        self.assertEqual([r["height"] for r in watch.load(NODE)], [100])
        watch.record(NODE, None, now - 300)
        watch.record(NODE, {**UP, "height": 140}, now)
        self.assertEqual([r["height"] for r in watch.load(NODE)], [100, None, 140])
        self.assertEqual([r["active"] for r in watch.load(NODE, now - 400)], [0, 1])

    def test_a_line_being_written_is_read_when_it_is_complete(self):
        now = int(time.time())
        watch.record(NODE, UP, now - 300)
        p = watch.history_path(NODE)
        with p.open("a", newline="") as f:
            f.write(f"{now},1,1")
        self.assertEqual(len(watch.load(NODE)), 1)
        with p.open("a", newline="") as f:
            f.write(",1,120,120,8,8,18\r\n")
        self.assertEqual([r["height"] for r in watch.load(NODE)], [100, 120])

    def test_pruned_and_deleted_files(self):
        now = int(time.time())
        for ts in (now - 400 * 86400, now):
            watch.record(NODE, UP, ts)
        self.assertEqual(len(watch.load(NODE)), 2)
        watch.prune(watch.history_path(NODE))
        self.assertEqual(len(watch.load(NODE)), 1)
        watch.history_path(NODE).unlink()
        self.assertEqual(watch.load(NODE), [])


class Checks(Local):
    def watcher(self, cfg, latest=lambda: None):
        self.told = []
        return watch.Watcher(lambda: cfg, lambda *a: self.told.append(a), latest=latest)

    def test_nodes_are_checked_at_the_same_time(self):
        nodes = [{**NODE, "host": f"192.0.2.{i}"} for i in (1, 2)]
        w = self.watcher({"nodes": nodes, "alerts": {"enabled": True}})
        both = threading.Barrier(2, timeout=5)   # breaks when the second check waits for the first
        seen = []
        w.check_node = lambda n, *_a: (both.wait(), seen.append(n["host"]))
        w.check_all(w.get_cfg())
        self.assertEqual(sorted(seen), ["192.0.2.1", "192.0.2.2"])

    def test_first_look_reads_unwatched_nodes_and_changes_nothing(self):
        w = self.watcher({"nodes": [NODE], "alerts": {"enabled": False, "auto_drop": True}})
        seen = []
        w.check_node = lambda n, al, *_a: seen.append(al["auto_drop"])
        w.check_all(w.get_cfg())
        self.assertEqual(seen, [])
        w.check_all(w.get_cfg(), once=True)
        self.assertEqual(seen, [False])

    def test_a_release_is_told_once(self):
        w = self.watcher({"nodes": [NODE], "alerts": {"enabled": True}},
                         latest=lambda: {"version": "0.3.0-testnet.1", "tag": "v0.3.0-testnet.1"})
        w.check_node = lambda n, *_a: w.state.setdefault(watch.node_name(n), {}).update(installed="0.2.0-testnet.1")
        w.check_all(w.get_cfg())
        w.check_all(w.get_cfg())
        self.assertEqual([t[2] for t in self.told], ["heartwood upgrade available"])


if __name__ == "__main__":
    unittest.main()
