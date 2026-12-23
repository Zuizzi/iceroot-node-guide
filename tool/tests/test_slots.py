"""Run from tool/: python -m unittest discover tests"""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import node_slots as sl  # noqa: E402
import node_theme as theme  # noqa: E402

ME = "me"
EPOCH = 1_000_000
CK = sl.Clock(EPOCH)


def snap(mine, now, made=(), tip=None, seated=True):
    """Round 11 (slots 530-582), my slot at position mine (from 1). made: positions with a block."""
    order = [f"v{i}" for i in range(53)]
    if seated:
        order[mine - 1] = ME
    first = CK.first(11)
    m = {first + p - 1: 5000 + p for p in made}
    return {"clock": CK, "at": now, "offset": 0, "order": order, "order_round": 11, "address": ME, "made": m,
            "made_to": max(m, default=-1), "tip_slot": first + tip - 1 if tip else max(m, default=-1)}


def at(pos, sec=0):
    return CK.start(CK.first(11) + pos - 1) + sec


class Slots(unittest.TestCase):
    def test_before(self):
        now = at(22)
        v = sl.view(snap(31, now, range(1, 22)), now)
        self.assertEqual((v["round"], v["pos"], v["mine"], v["state"], v["left"]), (11, 22, 31, "before", 72))
        self.assertFalse(sl.safe(v, sl.RESTART_NEEDS))
        self.assertTrue(sl.after_slot_works(v, sl.RESTART_NEEDS))
        self.assertFalse(sl.after_slot_works(v, sl.UPGRADE_NEEDS))

    def test_far_before_is_safe(self):
        now = at(2)
        self.assertTrue(sl.safe(sl.view(snap(40, now, [1]), now), sl.UPGRADE_NEEDS))

    def test_after_needs_the_block(self):
        now = at(12)
        self.assertFalse(sl.safe(sl.view(snap(10, now, range(1, 10)), now), 120))
        v = sl.view(snap(10, now, range(1, 12)), now)
        self.assertEqual((v["state"], v["block"], v["free"]), ("after", 5010, 42 * 8))
        self.assertTrue(sl.safe(v, 240))

    def test_after_a_missed_slot(self):
        now = at(13)
        v = sl.view(snap(10, now, [p for p in range(1, 13) if p != 10]), now)
        self.assertTrue(v["missed"])
        self.assertEqual(v["cells"][9], "missed")
        self.assertTrue(sl.safe(v, 120))

    def test_end_of_round_is_not_safe(self):
        now = at(45)
        self.assertFalse(sl.safe(sl.view(snap(10, now, range(1, 45)), now), 120))

    def test_in_the_slot(self):
        now = at(10, 4)
        v = sl.view(snap(10, now, range(1, 10)), now)
        self.assertEqual(v["state"], "now")
        self.assertFalse(sl.safe(v, 0))

    def test_new_round_without_its_order(self):
        now = at(54)
        v = sl.view(snap(10, now, range(1, 54)), now)
        self.assertEqual((v["round"], v["state"]), (12, "wait"))
        self.assertFalse(sl.safe(v, 120))

    def test_no_seat_and_stale(self):
        now = at(5)
        s = snap(1, now, range(1, 5), seated=False)
        self.assertTrue(sl.safe(sl.view(s, now), 240))
        self.assertIsNone(sl.view(s, now + sl.STALE + 1))
        self.assertFalse(sl.safe(None, 120))

    def test_gap_is_only_missed_when_the_list_reaches_the_tip(self):
        now = at(20)
        v = sl.view(snap(40, now, range(1, 10), tip=19), now)
        self.assertEqual(v["cells"][12], "late")

    def test_wrong_pc_clock(self):
        now = at(22)
        s = snap(31, now - 100, range(1, 22))
        s["offset"] = 100
        self.assertEqual(sl.view(s, now - 100)["left"], 72)

    def test_days(self):
        now = time.time()
        d = sl.by_day([now - 60, now - 86400 * 30], now)
        self.assertEqual(len(d), 7)
        self.assertEqual(sum(len(x[2]) for x in d), 1)
        self.assertTrue(all(a[1] == b[0] for a, b in zip(d, d[1:])))

    def test_theme_colours_are_distinct(self):
        self.assertEqual(set(theme.THEMES["dark"]), set(theme.THEMES["light"]))
        for name, t in theme.THEMES.items():
            keys = [k for k in t if not k.startswith("t")]
            self.assertEqual(len({t[k] for k in keys}), len(keys), name)


if __name__ == "__main__":
    unittest.main()
