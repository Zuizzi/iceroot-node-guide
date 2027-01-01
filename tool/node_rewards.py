"""IceRoot Node Tool - ROOT a validator earned, from the public testnet API (no GUI code).

Each block of the indexer carries forger_payout: the block reward without the share of the two network funds, plus the
forger's part of the fees. The sums are exact once every block is read. Slotwatch (dashboard/) counts the same way.
"""
import json
import time

import node_net as net
import node_slots as slots

START = net.TESTNET.reward_start                       # blocks before this height paid nothing
WEEK = 7 * 86400
KEEP = WEEK + 2 * 86400             # seconds for which single blocks are kept; older ones are only a sum
ROOT = 10 ** 18
TIERS = (10, 21, 32, 43, 53)        # last seated rank of each reward tier


def per_day(tiers, given_bp, rank, filled, slot_s=8, seats=53):
    """Estimate at today's rank. filled: share of slots with a block. None when something is not known."""
    tier = next((i for i, last in enumerate(TIERS) if rank and rank <= last), None)
    if tier is None or not tiers or len(tiers) != len(TIERS) or filled is None:
        return None
    return int(tiers[tier]) / ROOT * (1 - given_bp / 10000) * 86400 / (slot_s * seats) * filled


class Ledger:
    """Payouts of one validator's blocks. Finished blocks are kept in a file, so a start reads only the new ones."""

    def __init__(self, address, ask=slots.ask, path=None):
        self.address, self.ask, self.path = address, ask, path
        self.top = START - 1        # every block up to this height is counted
        self.old = [0, 0]           # blocks, payout: older than KEEP
        self.rows = []              # [height, time, payout], newest first
        self.fresh = []             # the same above top, read again until they are final
        self.part = None            # an unfinished read: [rows, next max_block or None, blocks left]
        self.whole = False
        try:
            d = json.loads(path.read_text("utf-8")) if path else {}
            if d.get("address") == address:
                self.top, self.old, self.rows = int(d["top"]), [int(x) for x in d["old"]], [list(map(int, r)) for r in d["rows"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def read(self, final, seconds=5):
        """Read what is new, at most for about this long; call again until .whole. final: last final height."""
        end = time.monotonic() + seconds
        if self.part is None:
            self.part = [[], None, 0]
        while True:
            rows, cursor, _left = self.part
            body = {"validator_identifier": {"address": self.address}, "min_block": self.top + 1, "limit": 100}
            if cursor is not None:
                body["max_block"] = cursor
            page = self.ask(slots.INDEXER, "/search/blocks", body)[0]
            got = [[b["block_identifier"]["index"], b["timestamp"] // 1000, int(b["forger_payout"])] for b in page["blocks"]]
            rows += got
            left = page["total_count"] - len(got)
            if left <= 0 or not got:
                break
            self.part[1:] = got[-1][0] - 1, left
            if time.monotonic() > end:
                return
        self.part = None
        self.whole = True
        self.fresh = [r for r in rows if r[0] > final]
        done = [r for r in rows if r[0] <= final]
        if done:
            self.top, self.rows = done[0][0], done + self.rows
            cut = time.time() - KEEP
            for r in self.rows:
                if r[1] < cut:
                    self.old[0] += 1
                    self.old[1] += r[2]
            self.rows = [r for r in self.rows if r[1] >= cut]
            self._save()

    def _save(self):
        if self.path:
            try:
                self.path.write_text(json.dumps({"address": self.address, "top": self.top, "old": self.old,
                                                 "rows": self.rows}), "utf-8")
            except OSError:
                pass

    def sums(self, now):
        """{"today" | "week" | "total": (ROOT, blocks, exact)}, or None before the first answer."""
        rows = (self.part[0] if self.part and not self.whole else self.fresh) + self.rows
        left = self.part[2] if self.part and not self.whole else 0
        if not self.whole and not (self.part and self.part[0]):
            return None
        lt = time.localtime(now)
        midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        # a first read goes back in time: what lies after its oldest block is complete
        reach = self.part[0][-1][1] if left else 0
        mean = sum(r[2] for r in rows) / len(rows) if rows else 0
        pace = len(rows) / max(1, now - rows[-1][1]) if rows else 0      # blocks per second so far

        def part(since):
            hit = [r[2] for r in rows if r[1] >= since]
            miss = min(left, round(pace * max(0, reach - since)))
            return (sum(hit) + mean * miss) / ROOT, len(hit) + miss, since >= reach
        return {"today": part(midnight), "week": part(now - WEEK),
                "total": ((self.old[1] + sum(r[2] for r in rows) + mean * left) / ROOT, self.old[0] + len(rows) + left, not left)}


def text(value):
    """(ROOT, blocks, exact) -> '2,941.06', or 'Est. 2,941' while it is not exact."""
    return f"{value[0]:,.2f}" if value[2] else f"Est. {value[0]:,.0f}"
