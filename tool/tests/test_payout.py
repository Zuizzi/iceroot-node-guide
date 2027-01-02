"""The payout engine against a small chain made of dictionaries: nobody is paid twice, and nothing goes out in doubt."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import node_payout as p

R, W, V = p.ROOT, "wallet", "validator"
ROOT_CUR = {"symbol": "ROOT", "metadata": {"asset_id": "0" * 64}}


class Chain:
    """The answers of relay and indexer. Blocks are final after `lag` more blocks."""

    def __init__(self, voters, owed=None, balance=1000 * R):
        self.voters, self.old = dict(voters), {}            # old: left during the day
        self.expected = dict(voters)
        self.owed, self.balance, self.nonce = owed or sum(voters.values()), balance, 0
        self.height, self.lag, self.txs, self.pool, self.credit = 100, 5, {}, {}, {}
        self.start, self.now = p.EPOCH + 9 * p.DAY, p.EPOCH + 10 * p.DAY + 7200
        self.declared, self.refuse, self.down, self.sent = W, None, False, []

    def sharing(self, voter=None):
        end = self.start + p.DAY
        iv = {"start_ms": self.start * 1000, "end_ms": end * 1000, "state": "settling" if self.now < end + p.DAY else "closed",
              "terms": {"payout_address": W, "share_basis_points": 2500, "interval_days": 1}, "pool": str(4 * self.owed),
              "owed": str(self.owed), "expected": str(sum(self.expected.values())), "credited": str(sum(self.credit.values())),
              "shortfall": str(sum(self.expected.values()) - sum(self.credit.values()))}
        if voter:
            iv["voter"] = {"expected": str(self.expected.get(voter, 0)), "credited": str(self.credit.get(voter, 0))}
        return [iv]

    def ask(self, base, path, body=None, timeout=0, tries=0):
        if self.down:
            raise p.ApiError("down")
        b = body or {}
        bal = {"balances": [{"value": str(self.balance), "currency": ROOT_CUR}]}
        if path == "/account/details":
            return {"nonce": str(self.nonce), "mempool_nonce": str(max([self.nonce, *self.pool]))}
        if path == "/account/balance":
            if "block_identifier" in b:
                n = sum(h <= b["block_identifier"]["index"] for h, _t in self.txs.values())
                return {**bal, "metadata": {"nonce": str(n)}}
            return bal
        if path == "/network/status":
            return {"metadata": {"finalized_height": self.height - self.lag}, "sync_status": {"synced": True}}
        if path == "/search/blocks":
            return {"blocks": [{"timestamp": self.now * 1000}]}
        if path == "/network/fees":
            return {"fees": {"min_fee": "31250000000000", "witness_allowance": {"ml-dsa-65": 3000}, "add_on_bytes": {"TRANSFER": 85}}}
        if path == "/validator/terms":
            t = {"share_basis_points": 2500, "interval_days": 1, "payout_address": self.declared,
                 "effective_from_ms": (p.EPOCH + p.DAY) * 1000}
            return {"in_force": t, "terms": [t]} if self.declared else {"terms": []}
        if path == "/validator/sharing":
            return {"intervals": self.sharing(b.get("voter"))}
        if path == "/validator/voters":
            rows = [{"address": a} for a in self.voters]
            return {"voters": rows[b["offset"]:b["offset"] + 100],
                    **({"next_offset": b["offset"] + 100} if b["offset"] + 100 < len(rows) else {})}
        if path == "/search/votes":
            return {"votes": [{"voter": a} for a in [*self.voters, *self.old]]}
        if path == "/search/transactions":
            hit = self.txs.get(b["transaction_identifier"]["hash"])
            return {"transactions": [{"block_identifier": {"index": hit[0]}}] if hit else []}
        if path == "/transaction/submit":
            tx = json.loads(b["transactions"][0]["signed_transaction"])
            self.sent.append(tx)
            if self.refuse:
                return {"invalid": [{"error": {"details": {"refusal": self.refuse}}}]}
            if tx["nonce"] in self.pool or tx["nonce"] <= self.nonce:
                return {"invalid": [{"error": {"details": {"refusal": "bad_nonce"}}}]}
            self.pool[tx["nonce"]] = tx
            return {"invalid": []}
        raise AssertionError(path)

    def block(self, n=1):
        """The next block takes what waits; then n-1 empty ones."""
        self.height += 1
        for nonce in sorted(self.pool):
            tx = self.pool.pop(nonce)
            self.nonce = nonce
            self.txs[tx["id"]] = self.height, tx
            for a, x in tx["outputs"]:
                self.credit[a] = self.credit.get(a, 0) + int(x)
                self.balance -= int(x)
        self.height += n - 1


class Engine(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.signed = 0

    def sign(self, q):
        self.signed += 1
        tx = {"id": f"tx{self.signed}", "nonce": q["nonce"], "outputs": q["outputs"]}
        return {"id": tx["id"], "nonce": q["nonce"], "fee": "1000", "hex": json.dumps(tx)}

    def run_(self, c, mode="live", **conf):
        """One start of the timer, from what is on the disk. Returns (problem key or None, status)."""
        pay = p.Payout({"validator": V, "wallet": W, "mode": mode, "minute": 19 * 60, "limit": "500", **conf}, self.dir, c.ask,
                       self.sign, lambda: c.now, lambda _t: None)
        pr = pay.run()
        return pr and pr[0], json.loads((self.dir / "status.json").read_text())

    def paid(self, c):
        self.assertEqual(c.credit, {a: x for a, x in c.expected.items() if x})

    def test_a_day(self):
        c = Chain({f"v{i:03}": (i + 1) * R // 1000 for i in range(600)})
        pr, s = self.run_(c)
        self.assertEqual((pr, s["sending"], len(c.sent)), (None, True, 3))
        self.assertEqual([len(t["outputs"]) for t in c.sent], [256, 256, 88])
        self.run_(c)                    # still in the pool: nothing new is signed
        c.block()
        self.run_(c)                    # on the chain, not final
        self.assertEqual(self.signed, 3)
        c.block(10)
        pr, s = self.run_(c)
        self.assertEqual((s["days"][-1]["state"], s["days"][-1]["voters"], s["sending"]), ("paid", 600, False))
        self.assertEqual(int(s["days"][-1]["total"]), sum(c.expected.values()))
        for _ in range(3):
            self.run_(c)
        self.assertEqual(self.signed, 3)
        self.paid(c)

    def test_not_before_its_time(self):
        c = Chain({"a": R})
        c.now = p.EPOCH + 10 * p.DAY + 3000
        pr, s = self.run_(c)
        self.assertEqual((pr, self.signed, s["next"]), (None, 0, p.EPOCH + 10 * p.DAY + 3600))

    def test_preview_sends_nothing_and_live_pays_the_same_day(self):
        c = Chain({"a": R, "b": 2 * R})
        _pr, s = self.run_(c, "preview")
        self.assertEqual((self.signed, c.sent, s["days"][-1]["state"], s["days"][-1]["total"]), (0, [], "preview", str(3 * R)))
        self.run_(c, "live")
        c.block(10)
        self.run_(c, "live")
        self.paid(c)

    def test_off(self):
        c = Chain({"a": R})
        self.run_(c, "off")
        self.assertEqual(self.signed, 0)

    def test_a_payment_by_hand_counts(self):
        c = Chain({"a": R, "b": 2 * R})
        c.credit = {"a": R, "b": R // 2}
        self.run_(c)
        self.assertEqual(c.sent[0]["outputs"], [["b", str(3 * R // 2)]])

    def test_a_voter_who_left_is_paid(self):
        c = Chain({"a": R})
        c.expected["gone"] = c.old["gone"] = 3 * R
        c.owed = 4 * R
        self.run_(c)
        c.block(10)
        self.run_(c)
        self.paid(c)

    def test_sum_must_fit(self):
        c = Chain({"a": R})
        c.expected["nobody knows"] = R
        c.owed = 2 * R
        self.assertEqual((self.run_(c)[0], self.signed), ("sum", 0))

    def test_limit_balance_and_address(self):
        c = Chain({"a": 20 * R})
        self.assertEqual((self.run_(c, limit="19.99")[0], self.signed), ("limit", 0))
        c.balance = 20 * R
        self.assertEqual((self.run_(c)[0], self.signed), ("balance", 0))
        c.balance = 21 * R              # topped up: it goes on by itself
        self.run_(c)
        self.assertEqual(self.signed, 1)
        (self.dir / "state.json").unlink()
        d = Chain({"a": R})
        d.declared = "other"
        self.assertEqual(self.run_(d)[0], "address")

    def test_look_and_alert_amount(self):
        c = Chain({"a": R})
        s = self.run_(c, alert="40")[1]
        self.assertEqual((s["alert"], self.run_(c)[1]["alert"]), ("40", "100"))
        c.balance = 7 * R
        self.assertEqual(p.look(c.ask, s), {"balance": str(7 * R), "terms": s["terms"]})

    def test_crash_after_signing(self):
        """The server stops between the disk and the network: the same bytes go out, never new ones."""
        c = Chain({"a": R})
        ask, c.ask = c.ask, lambda base, path, *a, **k: (_ for _ in ()).throw(SystemError) if path == "/transaction/submit" else ask(base, path, *a, **k)
        with self.assertRaises(SystemError):
            self.run_(c)
        c.ask = ask
        self.run_(c)
        c.block(10)
        self.run_(c)
        self.assertEqual((self.signed, len(c.txs)), (1, 1))
        self.paid(c)

    def test_lost_answer(self):
        """The payment arrived, but the answer did not."""
        c = Chain({"a": R})
        ask = c.ask

        def lossy(base, path, *a, **k):
            got = ask(base, path, *a, **k)
            if path == "/transaction/submit":
                raise p.ApiError("connection lost")
            return got
        c.ask = lossy
        self.run_(c)
        c.ask = ask
        c.block(10)
        self.run_(c)
        self.assertEqual(self.signed, 1)
        self.paid(c)

    def test_nonce_taken_by_the_wallets_owner(self):
        """Someone spends from the payout wallet at the same moment: what did not go out is paid again, the rest is not."""
        c = Chain({f"v{i:03}": R // 100 for i in range(300)})
        self.run_(c)
        c.pool[1] = {"id": "own", "nonce": 1, "outputs": []}
        for _ in range(4):
            c.block(10)
            self.run_(c)
        c.block(10)
        _pr, s = self.run_(c)
        self.assertEqual(s["days"][-1]["state"], "paid")
        self.assertEqual(int(s["days"][-1]["total"]), 3 * R)
        self.paid(c)

    def test_refused_payment_is_kept_and_told(self):
        c = Chain({"a": R})
        c.refuse = "fee_too_low"
        self.assertEqual(self.run_(c)[0], "refused")
        c.refuse = None
        self.run_(c)
        c.block(10)
        self.run_(c)
        self.assertEqual(self.signed, 1)
        self.paid(c)

    def test_missed(self):
        c = Chain({"a": R}, balance=0)
        self.assertEqual(self.run_(c)[0], "balance")
        c.now += p.DAY
        _pr, s = self.run_(c)
        self.assertEqual((s["days"][-1]["state"], self.signed), ("missed", 0))

    def test_api_down_is_told_after_half_an_hour(self):
        c = Chain({"a": R})
        c.down = True
        self.assertEqual([self.run_(c)[0] for _ in range(6)], [None] * 5 + ["api"])
        c.down = False
        self.assertIsNone(self.run_(c)[0])

    def test_damaged_state_stops(self):
        (self.dir / "state.json").write_text("{")
        with self.assertRaises(ValueError):
            self.run_(Chain({"a": R}))
        self.assertEqual(self.signed, 0)

    def test_undeclared(self):
        c = Chain({"a": R})
        c.declared = None
        pr, s = self.run_(c)
        self.assertEqual((pr, s["terms"], self.signed), (None, None, 0))


class Sums(unittest.TestCase):
    def test_fee_is_the_specifications(self):
        f = {"min_fee": "31250000000000", "witness_allowance": 3000, "transfer": 85}
        self.assertEqual([p.fee(1, f), p.fee(1, f, first=True), p.fee(2, f, 2)],
                         [9875000000000000, 40375000000000000, 10656250000000000])
        self.assertEqual(p.fee_sum(663, f)[1], 3)

    def test_times(self):
        end = p.EPOCH + 5 * p.DAY
        self.assertEqual(p.last_end(end + 5), end)
        self.assertEqual(p.pay_at(end, 19 * 60), end + 3600)
        self.assertEqual(p.pay_at(end, 15 * 60), end + 21 * 3600)
        self.assertTrue(p.minute_ok(19 * 60) and p.minute_ok(16 * 60))
        self.assertFalse(p.minute_ok(17 * 60))
        self.assertEqual(p.local(p.minute_of("20:05")), "20:05")
        for bad in ("", "25:00", "8", "a:b"):
            self.assertRaises(ValueError, p.minute_of, bad)


if __name__ == "__main__":
    unittest.main()
