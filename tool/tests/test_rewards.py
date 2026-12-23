"""Run from tool/: python -m unittest discover tests"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_rewards as rw  # noqa: E402

NOW = time.mktime((2026, 12, 23, 12, 0, 0, 0, 0, -1))
PAY = 1_710_000_000_000_000_001     # too long for a float


class Chain:
    """Blocks of one validator, one every 7 minutes, the newest last."""

    def __init__(self, count, first=rw.START + 10):
        self.blocks = [(first + i * 53, NOW - (count - 1 - i) * 420) for i in range(count)]
        self.asked, self.fail = [], 0

    def ask(self, _base, _path, body):
        self.asked.append(body)
        if self.fail:
            self.fail -= 1
            raise OSError("busy")
        hit = [b for b in reversed(self.blocks) if body["min_block"] <= b[0] <= body.get("max_block", 10 ** 9)]
        return {"total_count": len(hit), "blocks": [
            {"block_identifier": {"index": h}, "timestamp": int(t * 1000), "forger_payout": str(PAY)}
            for h, t in hit[:body["limit"]]]}, None


class Rewards(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "rewards.json"
        real = time.time
        time.time = lambda: NOW
        self.addCleanup(setattr, time, "time", real)

    def ledger(self, chain, who="me"):
        return rw.Ledger(who, chain.ask, self.path)

    def test_sums(self):
        c = Chain(3000)
        led = self.ledger(c)
        led.read(c.blocks[-3][0])
        s = led.sums(NOW)
        self.assertEqual([v[1] for v in s.values()], [103, 1441, 3000])   # 12 h, 7 x 24 h, everything
        self.assertTrue(all(v[2] for v in s.values()))
        self.assertAlmostEqual(s["total"][0], 3000 * PAY / rw.ROOT, 6)
        self.assertEqual(led.old[1] % PAY, 0)                             # whole numbers, nothing rounded

    def test_a_restart_reads_only_what_is_new(self):
        c = Chain(3000)
        led = self.ledger(c)
        led.read(c.blocks[-3][0])
        c.asked.clear()
        again = self.ledger(c)
        again.read(c.blocks[-1][0])
        self.assertEqual((len(c.asked), c.asked[0]["min_block"]), (1, c.blocks[-3][0] + 1))
        self.assertEqual(again.sums(NOW), led.sums(NOW))
        again.read(c.blocks[-1][0])
        self.assertEqual(again.sums(NOW), led.sums(NOW))                  # nothing counted twice
        self.assertIsNone(self.ledger(c, "someone else").sums(NOW))

    def test_a_replaced_block_is_not_kept(self):
        c = Chain(50)
        led = self.ledger(c)
        led.read(c.blocks[-2][0])
        c.blocks.pop()
        led.read(c.blocks[-1][0])
        self.assertEqual(led.sums(NOW)["total"][1], 49)

    def test_estimate_until_everything_is_read(self):
        c = Chain(3000)
        led = self.ledger(c)
        led.read(0, seconds=-1)
        s = led.sums(NOW)
        self.assertFalse(s["total"][2])
        self.assertEqual(s["total"][1], 3000)
        self.assertFalse(s["week"][2])
        self.assertAlmostEqual(s["week"][1], 1441, delta=20)
        led.read(0, seconds=-1)
        self.assertTrue(led.sums(NOW)["today"][2])                        # its blocks are all in by now
        self.assertEqual(rw.text(led.sums(NOW)["today"]), "176.13")
        self.assertTrue(rw.text(s["total"]).startswith("Est. 5,1"))

    def test_goes_on_after_an_error(self):
        c = Chain(300)
        led = self.ledger(c)
        led.read(0, seconds=-1)
        c.fail = 1
        with self.assertRaises(OSError):
            led.read(0)
        led.read(0)
        self.assertEqual((led.whole, led.sums(NOW)["total"][1], len(c.asked)), (True, 300, 4))

    def test_no_reward_yet(self):
        led = self.ledger(Chain(0))
        led.read(0)
        self.assertEqual(led.sums(NOW)["total"], (0, 0, True))

    def test_per_day(self):
        tiers = [str(x * 10 ** 17) for x in (18, 19, 20, 21, 22)]
        self.assertAlmostEqual(rw.per_day(tiers, 1000, 10, 1), 330.11, 2)
        self.assertAlmostEqual(rw.per_day(tiers, 1000, 11, .5), 174.23, 2)
        self.assertIsNone(rw.per_day(tiers, 1000, None, 1))
        self.assertIsNone(rw.per_day(tiers, 1000, 54, 1))


if __name__ == "__main__":
    unittest.main()
