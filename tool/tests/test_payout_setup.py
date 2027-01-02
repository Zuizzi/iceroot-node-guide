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
CONF = {"validator": VALIDATOR, "minute": 19 * 60, "limit": "200", "alert": "100", "mode": "preview"}
TERMS = {"share_bp": 2500, "days": 1, "wallet": WALLET, "from": payout.EPOCH, "now_bp": 2500}


def state(**k):
    return {"at": NOW, "mode": "live", "wallet": WALLET, "validator": VALIDATOR, "minute": 1140, "limit": "200", "problem": None,
            "sending": False, "days": [], "balance": "500" + "0" * 18, "terms": TERMS, **k}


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
        return app._payout_conf(NODE, {"mode": "preview", "time": "20:00", "limit": "200", "alert": "100", "phrase": "", "password": "x", **k})

    def test_the_form_gives_settings_or_says_what_is_wrong(self):
        conf, phrase, password = self.form(App(), limit="150,5")
        self.assertEqual((conf["limit"], conf["validator"], phrase, password), ("150.5", VALIDATOR, None, "x"))
        self.assertEqual(payout.local(conf["minute"]), "20:00")
        for bad in ({"time": "25:00"}, {"limit": "-3"}, {"limit": "nan"}, {"limit": "1e3"}, {"limit": "0"}, {"alert": "x"}, {"alert": ""}, {"phrase": "one two"}):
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
        self.assertEqual(head(state(balance="99" + "0" * 18)), "Running low")
        self.assertEqual(head(state(problem=["low", "x"])), "On")       # the fixed warning of 2.6.0: the amount decides now
        self.assertEqual(head(state(at=NOW - 3600)), "Needs you")
        last = lambda *days: ps.view(state(days=list(days)), NOW)["facts"]["last"][:2]  # noqa: E731
        self.assertEqual(last(day("preview")), ("-", "nothing sent yet"))
        self.assertEqual(last({**day("paid", 2 * 10 ** 18), "sent": str(2 * 10 ** 18)}, day("missed"))[0], "2.00 tROOT")

    def test_alerts(self):
        d = {"active": "active", "api_ok": True, "synced": True, "payout": json.dumps(state(at=time.time(), problem=["limit", "Too much."]))}
        self.assertEqual(watch.problems(d, {}, {}), {"payout": "Too much."})
        self.assertEqual(watch.problems({**d, "payout": ""}, {}, {}), {})
        self.assertIn("payout", watch.problems({**d, "payout": json.dumps(state(at=time.time() - 3600))}, {}, {}))
        self.assertEqual(payout.problem(state(days=[day("missed")]), NOW)[0], "missed")

    def test_low_wallet(self):
        """By the amount in the settings, before a first payout too. A relay set up with 2.6.0 has no amount yet: 100."""
        e = lambda x: str(int(x * 10 ** 18))  # noqa: E731
        self.assertIn("99.50 tROOT, less than the 100 tROOT", payout.low(state(balance=e(99.5))))
        self.assertEqual(payout.low(state(balance=e(100))), "")
        self.assertIn("2,500.5", payout.low(state(balance=e(2500), alert="2500.5")))
        self.assertIn("about 0.4 payouts", payout.low(state(balance=e(40), payouts_left=0.4)))
        for quiet in (None, state(balance="0", alert="0"), state(balance="0", mode="preview"), state(balance="0", mode="off"), state(balance=None)):
            self.assertEqual(payout.low(quiet), "")
        d = {"active": "active", "api_ok": True, "synced": True}
        now = lambda **k: {**d, "payout": json.dumps(state(at=time.time(), **k))}  # noqa: E731
        low = watch.problems(now(balance="0", problem=["low", "x"]), {}, {})
        self.assertEqual(list(low), ["payout_low"])
        self.assertEqual(watch.changes({}, low)[0][1], "Payout wallet is running low")
        self.assertEqual(watch.changes(low, watch.problems(now(), {}, {})), [("ok", "Payout wallet is filled up", "")])

    def test_a_look_at_the_chain_is_newer_than_the_relay(self):
        s = state(terms={**TERMS, "wallet": VALIDATOR}, problem=["address", "x"], balance="1", payouts_left=0.1)
        seen = {"balance": "300" + "0" * 18, "terms": TERMS}
        self.assertIs(payout.newer(s, (NOW - 1, seen)), s)
        got = payout.newer(s, (NOW + 1, seen))
        self.assertEqual((ps.view(got, NOW)["head"], ps.view(got, NOW)["facts"]["balance"][:2]), ("On", ("300.00", "tROOT")))

    def test_paid_is_told_once(self):
        a, b = state(days=[day("sending")]), state(days=[day("paid")])
        self.assertEqual(payout.paid(a, b), ["1.00 tROOT to 3 voters"])
        self.assertEqual(payout.paid(b, b), [])
        self.assertEqual(payout.paid(None, b), [])

    def test_status_survives_the_relay_answer(self):
        s = state(problem=["api", "a=b"])
        self.assertEqual(payout.status(ops.parse_status("active=active\npayout=" + json.dumps(s))), s)
        self.assertIsNone(payout.status(ops.parse_status("payout=")))


if __name__ == "__main__":
    unittest.main()
