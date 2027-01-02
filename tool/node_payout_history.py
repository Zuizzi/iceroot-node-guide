"""Slotwatch - what the payout wallet has sent to each voter, read from the public indexer (no GUI code).

The chain is the record: it has every payment, also those from before this version, and none that failed. Payouts carry the
memo "voter rewards <date>" (node_payout.py) with the day on which the reward day began, so other transfers of the wallet,
like emptying it, do not count. Final payments never change: they are kept in a file and only newer blocks are read.
"""
import calendar
import json
import re
import time

import node_payout as payout
from node_net import UNIT
from node_payout_setup import STATE, moment

DAYS = 7
MEMO = re.compile(r"voter rewards (\d{4})-(\d\d)-(\d\d)")
PAGE = 10                   # a payment to 256 voters is 200 KB in the indexer's answer


def start_of(memo):
    """Start of the reward day that a payment is for, or None when it is not a payout."""
    m = MEMO.fullmatch(memo or "")
    return calendar.timegm((*map(int, m.groups()), 0, 0, 0)) + payout.EPOCH % payout.DAY if m else None


class History:
    """wallet: its address. path: the file that keeps what was read, for one wallet."""

    def __init__(self, wallet, path, ask=payout.ask):
        self.wallet, self.path, self.ask = wallet, path, ask
        self.top = 0            # every block up to this height is counted
        self.days = {}          # {start of the reward day: {"fee", "txs", "to": {voter: amount}}}
        self.old = {}           # {voter: [amount, payouts]} of the days before those
        try:
            d = json.loads(path.read_text("utf-8"))
            if d["wallet"] == wallet:
                self.top, self.days, self.old = d["top"], {int(k): v for k, v in d["days"].items()}, d["old"]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def read(self, now):
        """Add the payments that became final since the last time."""
        final = self.ask(payout.INDEXER, "/network/status")["metadata"]["finalized_height"]
        if final <= self.top:
            return
        body, rows, offset = {"sender": self.wallet, "min_block": self.top + 1, "max_block": final, "limit": PAGE}, [], 0
        while offset is not None:
            page = self.ask(payout.INDEXER, "/search/transactions", {**body, "offset": offset})
            rows += [self._payment(t["transaction"]) for t in page["transactions"]]
            offset = page.get("next_offset")
        days = {k: {**v, "to": dict(v["to"])} for k, v in self.days.items()}
        for start, fee, outputs in filter(None, rows):
            d = days.setdefault(start, {"fee": 0, "txs": 0, "to": {}})
            d["fee"] += fee
            d["txs"] += 1
            for to, x in outputs:
                d["to"][to] = d["to"].get(to, 0) + x
        # a payment can be late, so days stay apart for a while longer than they are shown
        old, cut = {a: list(x) for a, x in self.old.items()}, payout.last_end(now) - (DAYS + 7) * payout.DAY
        for start in [k for k in days if k < cut]:
            for a, x in days.pop(start)["to"].items():
                had = old.setdefault(a, [0, 0])
                had[0] += x
                had[1] += 1
        self.top, self.days, self.old = final, days, old
        try:
            self.path.write_text(json.dumps({"wallet": self.wallet, "top": final, "days": days, "old": old}), "utf-8")
        except OSError:
            pass

    @staticmethod
    def _payment(tx):
        """(start of the reward day, fee, [(voter, amount)]), or None."""
        m = tx["metadata"]
        start = start_of(m.get("memo"))
        if start is None or m["type_name"] != "TRANSFER" or int(m["body"]["asset_id"], 16) or any(o["status"] != "SUCCESS" for o in tx["operations"]):
            return None
        return start, int(m["fee"]), [(o["recipient"], int(o["amount"])) for o in m["body"]["outputs"]]

    def all_time(self):
        """{voter: [amount, payouts]}"""
        out = {a: list(x) for a, x in self.old.items()}
        for d in self.days.values():
            for a, x in d["to"].items():
                had = out.setdefault(a, [0, 0])
                had[0] += x
                had[1] += 1
        return out


def rows(amounts, name):
    """Lines of the list: [address, name or "", amount as text, number of payouts], the largest first."""
    return [[a, name(a), payout.amount(x, 4), n] for a, (x, n) in sorted(amounts.items(), key=lambda v: (-v[1][0], v[0]))]


def view(h, s, now, name=lambda _a: ""):
    """The Payout history page: a tab for each of the last days that had one, and one for all time.
    h: History. s: the payout status of the relay. Each tab: key, tab, total, text, label, color, rows."""
    known = {d["start"]: d for d in s.get("days") or []}
    first, tabs = payout.last_end(now) - DAYS * payout.DAY, []
    for start in sorted({*known, *h.days}, reverse=True):
        d, got = known.get(start, {}), h.days.get(start)
        end = d.get("end", start + payout.DAY)
        if end <= first or not d and not got:
            continue
        sent = d.get("at") if d.get("state") == "paid" else None
        when = moment(sent or payout.pay_at(end, s["minute"]), now)
        word, color = ("paid", "mute") if got else STATE.get(d["state"], (d["state"], "mute"))
        if d.get("state") in ("due", "sending", "missed"):
            word, color = STATE[d["state"]]
        total = sum(got["to"].values()) if got else int(d.get("total", 0))
        voters, fee = len(got["to"]) if got else d.get("voters", 0), got["fee"] if got else int(d.get("fee", 0))
        note = "" if got or not total else {
            "preview": "Nothing was sent, so there are no amounts for each voter.",
            "paid": "The payments are not final in the public index yet. Look again in some minutes."}.get(d["state"], "")
        text = (f"{voters:,} voter{'' if voters == 1 else 's'}, fees {payout.amount(fee)} {UNIT}, {word}" + (f" at {when.rsplit(' ', 1)[1]}" if sent else ""))
        if d.get("state") == "missed":
            text = d.get("text") or text
        tabs.append({"key": str(start), "tab": when.rsplit(" ", 1)[0], "total": payout.amount(total), "color": color, "text": text,
                     "label": "Paid that day" if got or d["state"] == "paid" else "Preview" if d["state"] == "preview" else "Not paid",
                     "note": note, "rows": rows({a: (x, 1) for a, x in got["to"].items()}, name) if got else []})
    everyone = h.all_time()
    total = sum(x for x, _n in everyone.values())
    return {"days": tabs, "all": {"key": "all", "label": "Paid to your voters", "total": payout.amount(total), "color": "mute", "note": "",
                                  "text": f"{len(everyone):,} voter{'' if len(everyone) == 1 else 's'} so far", "rows": rows(everyone, name)}}
