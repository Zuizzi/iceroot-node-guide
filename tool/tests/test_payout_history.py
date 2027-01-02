"""What each voter got: read from the chain once, kept, and shown by day and in total."""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_payout as payout  # noqa: E402
from node_payout_history import History, start_of, view  # noqa: E402

ONE, DAY = payout.ROOT, payout.DAY
LAST = payout.EPOCH + 30 * DAY          # the last reward day ended here
NOW = LAST + 3 * 3600


def memo(start):
    return "voter rewards " + time.strftime("%Y-%m-%d", time.gmtime(start))


def tx(height, memo_, outputs, **k):
    return {"height": height, "metadata": {"type_name": "TRANSFER", "memo": memo_, "fee": str(ONE // 10), "body": {
        "asset_id": "0" * 64, "outputs": [{"recipient": a, "amount": str(x)} for a, x in outputs]}, **k}, "operations": [{"status": "SUCCESS"}]}


class Chain:
    def __init__(self, txs, final):
        self.txs, self.final, self.asked = txs, final, []

    def __call__(self, _base, path, body=None, **_k):
        if path == "/network/status":
            return {"metadata": {"finalized_height": self.final}}
        self.asked.append(body)
        hit = [t for t in self.txs if body["min_block"] <= t["height"] <= body["max_block"]]
        cut, end = hit[body["offset"]:body["offset"] + 2], body["offset"] + 2
        return {"transactions": [{"transaction": t} for t in cut], **({"next_offset": end} if end < len(hit) else {})}


class Payments(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "payouts.json"
        self.old, self.first, self.second = LAST - 20 * DAY, LAST - 2 * DAY, LAST - DAY
        self.chain = Chain([tx(5, memo(self.old), [("a", ONE)]), tx(10, memo(self.first), [("a", ONE), ("b", 2 * ONE)]),
                            tx(11, memo(self.first), [("c", 3 * ONE)]), tx(12, "empty the wallet", [("owner", 99 * ONE)]),
                            tx(13, memo(self.first), [("x", ONE)], type_name="DONATION"), tx(20, memo(self.second), [("b", 4 * ONE)])], 15)

    def status(self, **k):
        return {"minute": 19 * 60, "days": [], **k}

    def test_the_memo_names_the_reward_day(self):
        self.assertEqual(start_of(memo(self.first)), self.first)
        self.assertIsNone(start_of("voter rewards"))
        self.assertIsNone(start_of(None))

    def test_only_final_payouts_count_and_each_once(self):
        h = History("w", self.path, self.chain)
        h.read(NOW)
        self.assertEqual(h.all_time(), {"a": [2 * ONE, 2], "b": [2 * ONE, 1], "c": [3 * ONE, 1]})
        h = History("w", self.path, self.chain)     # the app starts again: the first payments come from the file
        self.chain.final, self.chain.asked = 25, []
        h.read(NOW)
        h.read(NOW)
        self.assertEqual([b["min_block"] for b in self.chain.asked], [16])
        self.assertEqual(h.all_time(), {"a": [2 * ONE, 2], "b": [6 * ONE, 2], "c": [3 * ONE, 1]})
        self.assertEqual(History("other", self.path, self.chain).all_time(), {})

    def test_a_tab_for_each_day_and_one_for_all_time(self):
        self.chain.final = 25
        h = History("w", self.path, self.chain)
        h.read(NOW)
        v = view(h, self.status(), NOW, lambda a: "bea" if a == "b" else "")
        self.assertEqual([(d["tab"], d["total"]) for d in v["days"]], [("Today", "4.00"), ("Yesterday", "6.00")])
        self.assertEqual(v["days"][1]["rows"], [["c", "", "3.0000", 1], ["b", "bea", "2.0000", 1], ["a", "", "1.0000", 1]])
        self.assertIn("3 voters, fees 0.20 tROOT, paid", v["days"][1]["text"])
        self.assertEqual((v["all"]["total"], v["all"]["rows"][0]), ("11.00", ["b", "bea", "6.0000", 2]))

    def test_a_day_without_payments_says_why(self):
        h = History("w", self.path, self.chain)
        day = {"start": self.second, "end": LAST, "total": str(ONE), "fee": "0", "voters": 7}
        d, = view(h, self.status(days=[{**day, "state": "preview", "at": NOW}]), NOW)["days"]
        self.assertEqual((d["text"], d["rows"]), ("7 voters, fees 0.00 tROOT, preview, not sent", []))
        self.assertIn("Nothing was sent", d["note"])
        d, = view(h, self.status(days=[{**day, "state": "missed"}]), NOW)["days"]
        self.assertEqual((d["color"], d["note"]), ("brick", ""))


if __name__ == "__main__":
    unittest.main()
