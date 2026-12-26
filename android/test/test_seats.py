import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tool")]
sys.path.append(str(ROOT / "android/app/src/main/python"))
import node_seats as seats  # noqa: E402
import node_slots as slots  # noqa: E402


def validators(**votes):
    return {a: {"address": a, "name": a.upper(), "status": "active", "ranking": {"rank": i, "vote_weight": str(n * 10 ** 18)}}
            for i, (a, n) in enumerate(votes.items(), 1)}


class SeatTest(unittest.TestCase):
    def setUp(self):
        self.all = validators(a=900, b=500, c=400, x=450, y=420, z=10)
        self.feed = {"clock": slots.Clock(0, 8, 3, 0), "at": 1000, "order": ["b", "a", "c"], "order_round": 41, "made": {123: 77},
                     "made_to": 125, "tip_slot": 125}
        self.seats = {"every": 3, "all": self.all, "own": {"a": {"missed": 2, "filled": .5}}}

    def card(self, who):
        return seats.card(who, self.feed, self.seats, 1000)     # slot 125, round 41 = slots 123 to 125

    def test_margin(self):
        seated = {"a", "b", "c"}
        self.assertEqual([seats.margin(x, seated, self.all) for x in "acxz"], [450, -50, 50, -390])
        self.assertIsNone(seats.margin("nobody", seated, self.all))
        self.assertIsNone(seats.margin("a", set(self.all), self.all))

    def test_only_one_seat_changes_at_each_check(self):
        seated = {"a", "b", "c"}
        self.assertEqual([seats.turn(x, seated, self.all) for x in "abcxyz"], [None, None, 1, 1, None, None])
        self.all["y"]["ranking"]["vote_weight"] = str(510 * 10 ** 18)     # now y goes first, and x is not enough for b
        self.assertEqual([seats.turn(x, seated, self.all) for x in "bcxy"], [None, 1, None, 1])
        self.all["x"]["ranking"]["vote_weight"] = str(505 * 10 ** 18)
        self.assertEqual([seats.turn(x, seated, self.all) for x in "bcxy"], [2, 1, 2, 1])

    def test_a_resigned_validator_leaves_first(self):
        self.all["a"]["status"] = "resigned"
        self.assertEqual([seats.turn(x, {"a", "b", "c"}, self.all) for x in "acxy"], [1, 2, 1, 2])

    def test_check_time(self):
        ck = self.feed["clock"]
        self.assertEqual([ck.round(ck.slot(seats.check_at(ck, 1000, 3, n))) for n in (1, 2)], [42, 45])

    def test_card(self):
        a = self.card("a")
        self.assertEqual((a["name"], a["word"], a["ncolor"]), ("A", "Has a seat", "mute"))
        self.assertEqual([a["facts"][k][0] for k in ("rank", "margin", "slot", "missed", "filled")], ["1", "450", "Missed", "2", "50.0%"])
        self.assertEqual(self.card("b")["facts"]["slot"][:2], ("Made", "block 77"))
        c = self.card("c")
        self.assertEqual((c["facts"]["short"][0], c["facts"]["slot"][0], c["ncolor"]), ("50.0", "Now", "brick"))
        x = self.card("x")
        self.assertEqual((x["word"], x["ncolor"], x["facts"]["slot"][0]), ("No seat", "ok", "-"))
        self.assertEqual(self.card("nobody")["word"], "Not registered")

    def test_before_the_first_answer(self):
        self.assertEqual(seats.card("a", {}, {"every": 3}, 1000)["word"], "Reading...")
        self.assertEqual(seats.card("a", {}, {"every": 3, "error": "x"}, 1000)["word"], "Not available")

    def test_reader(self):
        asked = []

        def ask(base, path, body=None, **_k):
            asked.append(path)
            return {"/finality/configuration": {"election_check_rounds": 3},
                    "/validator/list": {"validators": list(self.all.values())[3 * (body or {}).get("offset", 0):][:3],
                                        "next_offset": None if (body or {}).get("offset") else 1},
                    "/finality/validator": {"pending_change": {"role": "leaving"}}, "/search/missed-slots": {"total_count": 4},
                    "/validator/reliability": {"windows": [{"produced": 9, "missed": 1}]},
                    "/search/blocks": {"blocks": [], "total_count": 0}}[path], None
        feed = type("Feed", (), {"snap": self.feed})
        with tempfile.TemporaryDirectory() as d:
            s = seats.Seats(lambda: ["a", "nobody"], lambda: True, feed, Path(d), ask)
            s.step()
            s.step()
        own = s.snap["own"]["a"]
        self.assertEqual((len(s.snap["all"]), own["missed"], own["filled"], own["change"], own["earned"]["total"][0]), (6, 4, .9, "leaving", 0))
        self.assertEqual((asked.count("/finality/configuration"), asked.count("/validator/reliability")), (1, 1))


if __name__ == "__main__":
    unittest.main()
