"""Relay and forger are upgraded together from either page. Needs Tk only for the import: no window is opened."""
import importlib.machinery
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOL))
import node_forger as forger  # noqa: E402
import node_ops as ops  # noqa: E402

try:
    import tkinter  # noqa: F401
    loader = importlib.machinery.SourceFileLoader("node_tool", str(TOOL / "iceroot_node_tool.pyw"))
    app = importlib.util.module_from_spec(importlib.util.spec_from_loader("node_tool", loader))
    loader.exec_module(app)
except ImportError:
    app = None

OLD, NEW = "0.2.0-testnet.1", "0.2.1-testnet.1"
RELAY = {"name": "relay", "host": "192.0.2.1", "port": 22, "user": "node", "role": "relay"}
FORGER = {"name": "forger", "host": "192.0.2.2", "port": 22, "user": "node", "role": "forger", "relay": "relay"}


@unittest.skipUnless(app, "Tk is not installed")
class Pair(unittest.TestCase):
    def tool(self, current, relay=OLD, forger_v=OLD, nodes=(RELAY, FORGER), fail=None, synced=True):
        """An App without a window. fail: (host, step) that returns an error."""
        a = app.App.__new__(app.App)
        steps = self.steps = []
        release = {"192.0.2.1": relay, "192.0.2.2": forger_v}
        self.shown = []

        class Server:
            def __init__(self, host):
                self.host = host

            def run(self, script, on_line=None):
                kind = {ops.PASS_CHECK: "check", ops.STATUS: "status", forger.FORGER_STOP: "stop",
                        forger.FORGER_START: "start"}.get(script, "upgrade")
                steps.append((self.host[-1], kind))
                api = '{"sync_status":{"synced":%s,"current_index":5}}' % str(synced).lower()
                bad = (self.host, kind) == fail
                if kind == "upgrade" and not bad:
                    release[self.host] = NEW
                return int(bad), f"active=active\napi={api}"

        def status(fields):
            host = fields[0]
            return {"active": "active", "release": "v" + release[host]}
        a.__dict__.update(
            cfg={"nodes": list(nodes), "backup_db": False}, latest={"tag": "v" + NEW, "version": NEW},
            installed=relay if current["role"] == "relay" else forger_v, events=[],
            node_last={"relay": (1, {"release": "v" + relay}), "forger": (1, {"release": "v" + forger_v})},
            log=lambda *_a: None, _current_node=lambda: current, _ensure_node=lambda f: Server(f[0]),
            _t_status=status, ui=lambda f: f())
        for name in ("showinfo", "showerror"):
            m = mock.patch.object(app.messagebox, name, lambda title, text, parent=None, k=name: self.shown.append((k, title, text)))
            m.start()
            self.addCleanup(m.stop)
        a._event = lambda *e: a.events.append(e[:2])
        return a

    def run_pair(self, a):
        with mock.patch.object(ops, "run_detached", lambda n, s, on_line=None: n.run(s)[0]), \
                mock.patch.object(app.time, "sleep"):
            a._t_pair_upgrade(*a._linked(), "v" + NEW)
        return [s for s in self.steps if s[1] not in ("check", "status")]

    def test_both_pages_find_the_pair(self):
        for page in (RELAY, FORGER):
            self.assertEqual(self.tool(page)._linked(), (RELAY, [FORGER]))

    def test_a_server_saved_twice_still_finds_its_forger(self):
        twin = {**RELAY, "name": "relay again", "user": "other"}
        self.assertEqual(self.tool(twin, nodes=(twin, RELAY, FORGER))._linked(), (RELAY, [FORGER]))

    def test_a_relay_alone_has_no_pair(self):
        self.assertEqual(self.tool(RELAY, nodes=(RELAY,))._linked(), (None, []))
        self.assertEqual(self.tool(FORGER, nodes=(FORGER,))._linked(), (None, []))

    def test_either_page_offers_the_upgrade_when_one_is_behind(self):
        for page in (RELAY, FORGER):
            self.assertTrue(self.tool(page, relay=NEW)._can_upgrade())
            self.assertTrue(self.tool(page, forger_v=NEW)._can_upgrade())
            self.assertFalse(self.tool(page, relay=NEW, forger_v=NEW)._can_upgrade())

    def test_the_relay_page_upgrades_both(self):
        a = self.tool(RELAY)
        a.v_backup = mock.Mock(get=lambda: False)
        a._slot_view = lambda: None
        a.task = lambda fn, label: fn(None)
        with mock.patch.object(app.messagebox, "askyesno", return_value=True), \
                mock.patch.object(app.slots, "safe", return_value=True), \
                mock.patch.object(ops, "save_config"), \
                mock.patch.object(ops, "run_detached", lambda n, s, on_line=None: n.run(s)[0]):
            a.upgrade()
        self.assertEqual([s for s in self.steps if s[1] not in ("check", "status")],
                         [("2", "stop"), ("1", "upgrade"), ("2", "upgrade"), ("2", "start")])
        self.assertEqual(a.events, [("relay", "ok"), ("forger", "ok")])
        kind, title, text = self.shown[0]
        self.assertEqual((kind, title), ("showinfo", f"Upgrade to v{NEW} successful"))
        self.assertEqual(text.count(f"{OLD} -> {NEW}, running"), 2)

    def test_a_missing_passphrase_file_stops_nothing(self):
        self.assertEqual(self.run_pair(self.tool(RELAY, fail=("192.0.2.1", "check"))), [])
        self.assertIn("Nothing was changed", self.shown[0][2])

    def test_a_failed_relay_upgrade_starts_the_forger_again(self):
        a = self.tool(RELAY, fail=("192.0.2.1", "upgrade"))
        self.assertEqual(self.run_pair(a), [("2", "stop"), ("1", "upgrade"), ("2", "start")])
        self.assertEqual(a.events, [("relay", "bad"), ("forger", "bad")])
        kind, _title, text = self.shown[0]
        self.assertEqual(kind, "showerror")
        self.assertEqual(text.count(f"still on {OLD}, not upgraded"), 2)

    def test_a_forger_that_fails_is_started_again_and_named(self):
        a = self.tool(RELAY, fail=("192.0.2.2", "upgrade"))
        self.assertEqual(self.run_pair(a)[-1], ("2", "start"))
        self.assertEqual(a.events, [("relay", "ok"), ("forger", "bad")])
        self.assertEqual(self.shown[0][0], "showerror")

    def test_a_relay_that_already_has_it_is_a_success(self):
        self.run_pair(self.tool(FORGER, relay=NEW))
        self.assertEqual(self.shown[0][0], "showinfo")
        self.assertIn(f"already on {NEW}, running", self.shown[0][2])

    def test_a_process_left_on_the_old_release_is_no_success(self):
        d = {"active": "active", "release": "v" + NEW, "running": "v" + OLD}
        self.assertFalse(ops.upgrade_result(d, OLD, NEW)[0])
        self.assertFalse(ops.upgrade_result({**d, "running": None, "active": "inactive"}, OLD, NEW)[0])
        self.assertFalse(ops.upgrade_result({}, OLD, NEW)[0])

    def test_a_relay_that_does_not_sync_keeps_the_forger_stopped(self):
        self.assertEqual(self.run_pair(self.tool(RELAY, synced=False)), [("2", "stop"), ("1", "upgrade")])


if __name__ == "__main__":
    unittest.main()
