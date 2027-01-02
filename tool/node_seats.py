"""IceRoot Node Tool - rank, seat and record of your own validators, from the public testnet API.

node_slots.Feed knows the running round. This adds what is not in it, for any number of validators, and counts the
seat margin the same way as Slotwatch (dashboard/more.js, drawRace).
"""
import threading
import time

import node_rewards as rewards
import node_slots as slots
from node_net import UNIT

EVERY = 60              # seconds between looks at the list of validators
RECORD_EVERY = 1800     # ... and at the 30-day record
ROOT = 10 ** 18


def one_at_a_time(ask):
    """The indexer gives each visitor one large search at a time: its requests wait for each other."""
    lock = threading.Lock()

    def go(base, path, body=None, **more):
        if base != slots.INDEXER:
            return ask(base, path, body, **more)
        with lock:
            got = ask(base, path, body, **more)
        time.sleep(.02)     # one reader asks many times in a row: let the other one in between
        return got
    return go


def _votes(v):
    return int((v.get("ranking") or {}).get("vote_weight") or 0)


def margin(address, seated, all_):
    """Votes (in ROOT) above the best validator without a seat, or below the last one with a seat (negative).
    None when there is nobody to compare with."""
    me = all_.get(address)
    if not me:
        return None
    if address in seated:
        rest = [_votes(v) for a, v in all_.items() if a not in seated and v.get("status") == "active"]
        return (_votes(me) - max(rest)) / ROOT if rest else None
    held = [_votes(all_[a]) for a in seated if a in all_]
    return (_votes(me) - min(held)) / ROOT if held else None


def turn(address, seated, all_):
    """Number of the coming seat check (1 = the next) at which it loses or takes a seat if the votes stay as they are,
    or None. Each check gives the lowest seat to the best validator that waits, when that one has more votes."""
    lowest = sorted((v.get("status") == "active", _votes(v), a) for a, v in all_.items() if a in seated)
    best = sorted(((_votes(v), a) for a, v in all_.items() if a not in seated and v.get("status") == "active"), reverse=True)
    for n, ((active, votes, out), (more, in_)) in enumerate(zip(lowest, best), 1):
        if active and more <= votes:
            return None
        if address in (out, in_):
            return n
    return None


def amount(x):
    return f"{x:,.0f}" if x >= 100 else f"{x:,.1f}"


def check_at(ck, now, every, n=1):
    """Time of the n-th coming seat check: one runs at the start of every round divisible by every."""
    return ck.start(ck.first((ck.round(ck.slot(now)) // every + n) * every))


def _slot_fact(v):
    """This round's slot: (value, line under it, color, its color)."""
    st = v["state"] if v else "wait"
    if st == "wait":
        return "-", "reading the round", "ink", "mute"
    if st == "noseat":
        return "-", "not in this round", "ink", "mute"
    place = f"slot {v['mine']} of {v['seats']}"
    if st == "before":
        return time.strftime("%H:%M:%S", time.localtime(v["due"])), place, "ink", "mute"
    if st == "now":
        return "Now", place, "slot", "mute"
    if v["block"]:
        return "Made", f"block {v['block']:,}", "ink", "mute"
    return ("Missed", place, "miss", "mute") if v["missed"] else ("Over", "block not on the chain yet", "ink", "mute")


def card(address, feed, seats, now):
    """What the start screens show for one validator. feed, seats: the snapshots of both readers."""
    all_, own = seats.get("all") or {}, (seats.get("own") or {}).get(address, {})
    v = slots.view({**feed, "address": address}, now)
    me, order = all_.get(address), feed.get("order") or ()
    out = {"address": address, "name": (me or {}).get("name") or f"{address[:9]}...{address[-4:]}", "note": "", "ncolor": "mute",
           "facts": {"slot": _slot_fact(v)}}
    if not me:
        out["word"], out["color"] = ("Not registered", "brick") if all_ else ("Reading...", "mute")
        if not all_ and seats.get("error"):
            out["word"], out["note"] = "Not available", "The public testnet API does not answer."
        return out
    rank, seated = (me.get("ranking") or {}).get("rank"), address in order
    gap = margin(address, set(order), all_) if order else None
    out["facts"]["rank"] = str(rank or "-"), f"{len(order)} seats" if order else "", "ink", "mute"
    if gap is not None:
        out["facts"]["margin" if gap >= 0 else "short"] = (
            amount(abs(gap)), f"{UNIT} above the first without a seat" if seated and gap >= 0 else
            f"{UNIT} less than the first without a seat" if seated else
            f"{UNIT} more than the last seat" if gap >= 0 else f"{UNIT} less than the last seat",
            "brick" if seated and gap < 0 else "ink", "mute")
    n = own.get("missed")
    if n is not None:
        out["facts"]["missed"] = str(n), "last 24 hours", "miss" if n else "ink", "mute"
    if own.get("filled") is not None:
        out["facts"]["filled"] = f"{100 * own['filled']:.1f}%", "last 30 days", "ink", "mute"
    sums = feed.get("earned") if feed.get("address") == address else own.get("earned")
    if sums:
        out["facts"]["earned"] = rewards.text(sums["today"]), f"{rewards.text(sums['total'])} in all", "ink", "mute"

    status, change = me.get("status"), own.get("change")
    n, off = turn(address, set(order), all_) or 0, feed.get("offset", 0)
    ck = feed.get("clock")
    at = time.strftime("%H:%M", time.localtime(check_at(ck, now + off, seats["every"], n or 1) - off)) if ck else "-"
    if status != "active":
        out["word"], out["color"] = "Paused for inactivity" if status == "resigned_temporary" else "Resigned", "brick"
    elif not order:
        out["word"], out["color"] = "Reading...", "mute"
    else:
        out["word"], out["color"] = ("Has a seat", "ok") if seated else ("No seat", "warn")
    if change == "leaving":
        out["note"], out["ncolor"] = "It was voted out and gives up its seat soon.", "brick"
    elif change == "entering":
        out["note"], out["ncolor"] = "It won a seat and takes it soon.", "ok"
    elif status == "active" and order:
        if n:
            out["note"], out["ncolor"] = (f"With today's votes it is voted out at the check at {at}.", "brick") if seated else \
                (f"With today's votes it wins a seat at the check at {at}.", "ok")
        else:
            out["note"] = f"Next seat check at {at}."
        if me.get("vote_offline"):
            out["note"], out["ncolor"] = "It counts as offline: new votes for it are refused. " + out["note"], "brick"
    return out


class Seats(threading.Thread):
    """Reads the validators once a minute and at each new round while wanted() is true."""

    def __init__(self, addresses, wanted, feed, folder, ask, on_change=None):
        super().__init__(daemon=True)
        self.addresses, self.wanted, self.feed, self.folder, self.ask = addresses, wanted, feed, folder, ask
        self.on_change = on_change
        self.snap = {"every": 3}
        self.wake = threading.Event()
        self.ledgers, self.record_at = {}, {}

    def run(self):
        fails = 0
        while True:
            pause = 2
            if self.wanted():
                try:
                    self.step()
                    fails, pause = 0, self.pause()
                except Exception as e:  # noqa: BLE001  offline or the API is down: keep the last answer, try later
                    fails += 1
                    pause = min(60, 5 * fails)
                    self.snap = {**self.snap, "error": str(e) or e.__class__.__name__}
                if self.on_change:
                    self.on_change()
            self.wake.wait(pause)
            self.wake.clear()

    def pause(self):
        """At the latest a few seconds into the next round, when its seats are known."""
        s = self.feed.snap
        if not s.get("clock"):
            return 5
        ck, t = s["clock"], time.time() + s.get("offset", 0)
        return max(5, min(EVERY, ck.start(ck.first(ck.round(ck.slot(t)) + 1)) + 6 - t))

    def step(self):
        if not self.snap.get("asked"):
            conf = self.ask(slots.RELAY, "/finality/configuration")[0]
            self.snap = {**self.snap, "every": conf.get("election_check_rounds") or 3, "asked": True}
        all_, offset = {}, 0
        while offset is not None:
            page = self.ask(slots.RELAY, "/validator/list", {"limit": 100, "offset": offset})[0]
            all_.update((v["address"], v) for v in page["validators"])
            offset = page.get("next_offset")
        self.snap = {**self.snap, "all": all_, "error": None}
        for a in self.addresses():
            if a in all_:
                self.one(a)

    def _keep(self, address, **what):
        own = self.snap.get("own") or {}
        self.snap = {**self.snap, "own": {**own, address: {**own.get(address, {}), **what}}}

    def one(self, address):
        who, now = {"validator_identifier": {"address": address}}, time.time()
        change = self.ask(slots.RELAY, "/finality/validator", who)[0].get("pending_change")
        self._keep(address, change=(change or {}).get("role"))
        self._keep(address, missed=self.ask(slots.INDEXER, "/search/missed-slots", {
            **who, "min_time_ms": int((now - 86400) * 1000), "limit": 1})[0]["total_count"])
        if now - self.record_at.get(address, 0) > RECORD_EVERY:
            w = self.ask(slots.INDEXER, "/validator/reliability", {**who, "windows": [30]})[0]["windows"][0]
            due = w["produced"] + w["missed"]
            self._keep(address, filled=w["produced"] / due if due else None)
            self.record_at[address] = now
        if address != self.feed.snap.get("address"):     # the feed counts that one itself
            led = self.ledgers.setdefault(address, rewards.Ledger(address, self.ask, self.folder / f"rewards-{address[-12:]}.json"))
            while True:
                led.read(self.feed.snap.get("final") or 0)
                self._keep(address, earned=led.sums(time.time()))
                if led.whole or not self.wanted():
                    break
