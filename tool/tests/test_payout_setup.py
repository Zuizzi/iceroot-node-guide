"""python -m unittest tests/test_payout_setup.py (from the tool folder): settings and words of the voter rewards, and its alerts."""
import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_ops as ops  # noqa: E402
import node_payout as payout  # noqa: E402
import node_payout_setup as ps  # noqa: E402
import node_watch as watch  # noqa: E402

WALLET, VALIDATOR = "tice1" + "w" * 58, "tice1" + "v" * 58
NOW = payout.EPOCH + 30 * payout.DAY + 7200
CONF = {"validator": VALIDATOR, "minute": 19 * 60, "limit": "200", "mode": "preview"}
TERMS = {"share_bp": 2500, "days": 1, "wallet": WALLET, "from": payout.EPOCH, "now_bp": 2500}


def state(**k):
    return {"at": NOW, "mode": "live", "wallet": WALLET, "validator": VALIDATOR, "minute": 1140, "limit": "200", "problem": None,
            "sending": False, "days": [], "balance": "5" + "0" * 18, "terms": TERMS, **k}


def day(what, total=10 ** 18):
    end = payout.last_end(NOW)
    return {"start": end - payout.DAY, "end": end, "state": what, "total": str(total), "fee": "0", "voters": 3, "txs": 1}


class App(ps.PayoutFlows):
    def __init__(self, s=None):
        self.node_last, self.node_old = {"a@b": (0, {"payout": json.dumps(s)})} if s else {}, {}

    def _my_address(self):
        return VALIDATOR


NODE = {"host": "b", "port": 22, "user": "a", "name": "a@b"}


class Settings(unittest.TestCase):
    def setUp(self):
        zone = mock.patch.dict(os.environ, TZ="Europe/Zagreb")
        zone.start()
        time.tzset()
        self.addCleanup(time.tzset)
        self.addCleanup(zone.stop)      # runs first

    def form(self, app, **k):
        return app._payout_conf(NODE, {"mode": "preview", "time": "20:00", "limit": "200", "phrase": "", "password": "x", **k})

    def test_the_form_gives_settings_or_says_what_is_wrong(self):
        conf, phrase, password = self.form(App(), limit="150,5")
        self.assertEqual((conf["limit"], conf["validator"], phrase, password), ("150.5", VALIDATOR, None, "x"))
        self.assertEqual(payout.local(conf["minute"]), "20:00")
        for bad in ({"time": "25:00"}, {"limit": "-3"}, {"limit": "nan"}, {"limit": "1e3"}, {"limit": "0"}, {"phrase": "one two"}):
            with self.assertRaises(ValueError, msg=bad):
                self.form(App(), **bad)

    def test_sending_needs_the_declared_share_with_this_wallet(self):
        for s in (None, state(terms=None), state(terms={**TERMS, "wallet": VALIDATOR})):
            with self.assertRaises(ValueError):
                self.form(App(s), mode="live")
        self.assertEqual(self.form(App(state()), mode="live")[0]["mode"], "live")

    def test_share(self):
        self.assertEqual(App()._payout_share(NODE, {"share": "25"}), (VALIDATOR, 2500))
        self.assertEqual(App()._payout_share(NODE, {"share": "7,5 %"}), (VALIDATOR, 750))
        for bad in ("", "0", "101", "x", "-5"):
            with self.assertRaises(ValueError, msg=bad):
                App()._payout_share(NODE, {"share": bad})

    def test_root_script(self):
        sums = {"node_payout.py": "a" * 64, "payout-signer": "b" * 64}
        script = ps.apply_script(CONF, sums, "/home/a b")
        self.assertEqual(subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).stderr, "")
        self.assertNotIn("@KEEP@", script)
        self.assertIn(f"put payout-signer {'b' * 64} 755", script)
        self.assertIn("FROM='/home/a b/", script)
        words = " ".join(["abandon"] * 24)
        script = ps.apply_script(CONF, {}, "/home/a", words)
        self.assertEqual(subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True).stderr, "")
        # typed words reach the signer on its input, never in a command line, and a wallet that exists is not replaced
        self.assertTrue([ln for ln in script.splitlines() if words in ln] == [words])
        self.assertIn("has a payout wallet already", script)
        with self.assertRaises(ValueError):
            ps.apply_script(CONF, {}, "/home/a", "$(reboot) " * 12)


class Words(unittest.TestCase):
    def test_states(self):
        head = lambda s: ps.view(s, NOW)["head"]  # noqa: E731
        self.assertEqual(head(None), "Not set up")
        self.assertEqual(head(state()), "On")
        self.assertEqual(head(state(mode="off")), "Paused")
        self.assertEqual(head(state(mode="preview")), "Preview only")
        self.assertIn("declare", head(state(mode="preview", terms=None)))
        self.assertEqual(head(state(problem=["balance", "x"])), "Needs you")
        self.assertEqual(head(state(problem=["low", "x"])), "Running low")
        self.assertEqual(head(state(at=NOW - 3600)), "Needs you")
        self.assertEqual(ps.view(state(days=[day("paid")]), NOW)["facts"]["last"][0], "1.00")

    def test_alerts(self):
        d = {"active": "active", "api_ok": True, "synced": True, "payout": json.dumps(state(at=time.time(), problem=["limit", "Too much."]))}
        self.assertEqual(watch.problems(d, {}, {}), {"payout": "Too much."})
        self.assertEqual(watch.problems({**d, "payout": ""}, {}, {}), {})
        self.assertIn("payout", watch.problems({**d, "payout": json.dumps(state(at=time.time() - 3600))}, {}, {}))
        self.assertEqual(payout.problem(state(days=[day("missed")]), NOW)[0], "missed")

    def test_paid_is_told_once(self):
        a, b = state(days=[day("sending")]), state(days=[day("paid")])
        self.assertEqual(payout.paid(a, b), ["1.00 ROOT to 3 voters"])
        self.assertEqual(payout.paid(b, b), [])
        self.assertEqual(payout.paid(None, b), [])

    def test_status_survives_the_relay_answer(self):
        s = state(problem=["api", "a=b"])
        self.assertEqual(payout.status(ops.parse_status("active=active\npayout=" + json.dumps(s))), s)
        self.assertIsNone(payout.status(ops.parse_status("payout=")))


if __name__ == "__main__":
    unittest.main()
