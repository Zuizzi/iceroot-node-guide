"""IceRoot Node Tool - slots of the running round, from the public testnet API (no GUI code).

A round is 53 slots of 8 seconds, one for each seated validator. Their order changes every round and is known
only for the running one, so the time that is certainly free after your slot ends with the round.
"""
import email.utils
import json
import threading
import time
import urllib.error
import urllib.request

RELAY = "https://api-testnet.iceroot.com/api"
INDEXER = "https://api-testnet.iceroot.com/indexer/api"
NETWORK = {"blockchain": "iceroot", "network": "testnet"}
STALE = 40            # seconds without a fresh answer before the countdown is no longer trusted
RESTART_NEEDS = 120   # free seconds wanted before a restart
UPGRADE_NEEDS = 240   # ... and before an upgrade
DAYS = 7
HISTORY_EVERY = 300   # seconds between looks at the 7-day history


class ApiError(Exception):
    pass


def ask(base, path, body=None, timeout=12, opener=urllib.request.urlopen):
    """POST to the API. Returns (answer, server time or None). Tries again when the indexer is busy."""
    req = urllib.request.Request(base + path, data=json.dumps({"network_identifier": NETWORK, **(body or {})}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "node-tool"})
    for attempt in range(3):
        try:
            with opener(req, timeout=timeout) as r:
                date = email.utils.parsedate_tz(r.headers.get("Date") or "")
                return json.loads(r.read()), email.utils.mktime_tz(date) if date else None
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == 2:
                raise ApiError(f"HTTP {e.code}") from e
            time.sleep(1.5 * (attempt + 1))


# ---------------------------------------------------------------- slots

class Clock:
    """Slot times of the chain: round = shift + slot // seats."""

    def __init__(self, epoch, slot_s=8, seats=53, shift=1):
        self.epoch, self.slot_s, self.seats, self.shift = epoch, slot_s, seats, shift

    def slot(self, t):
        return int((t - self.epoch) // self.slot_s)

    def start(self, slot):
        return self.epoch + slot * self.slot_s

    def round(self, slot):
        return self.shift + slot // self.seats

    def first(self, rnd):
        return (rnd - self.shift) * self.seats


def view(s, now):
    """What the screens show at a moment. s = Feed snapshot, now = local time. None without usable data.

    state: before, now, after (your slot this round), noseat, or wait (the new round's order is not here yet).
    free: seconds until your slot can come again; None without a limit (no seat) or when it is not known.
    """
    if not s or not s.get("clock") or now - s.get("at", 0) > STALE:
        return None
    ck, t = s["clock"], now + s.get("offset", 0)
    cur = ck.slot(t)
    rnd = ck.round(cur)
    first = ck.first(rnd)
    end = ck.start(first + ck.seats)
    out = {"round": rnd, "pos": cur - first + 1, "seats": ck.seats, "round_left": max(0, int(end - t)),
           "mine": None, "due": None, "left": None, "free": None, "block": None}
    order = s.get("order") if s.get("order_round") == rnd else None
    made, tip = s.get("made", {}), s.get("tip_slot")
    cells = []
    for i in range(ck.seats):
        slot = first + i
        if slot in made:
            cells.append("made")
        elif slot == cur:
            cells.append("now")
        elif slot > cur:
            cells.append("todo")
        # a gap below the newest block is a missed slot, but only if the block list reaches that far
        elif tip is not None and slot < tip and s.get("made_to", -1) >= tip:
            cells.append("missed")
        else:
            cells.append("late")
    out["cells"] = cells
    if order is None:
        out["state"] = "wait"
    elif s.get("address") not in order:
        out["state"] = "noseat"
    else:
        i = order.index(s["address"])
        begin = ck.start(first + i)
        out.update(mine=i + 1, due=begin - s.get("offset", 0), block=made.get(first + i), missed=cells[i] == "missed")
        if t < begin:
            out.update(state="before", left=int(begin - t), free=int(begin - t))
        elif t < begin + ck.slot_s:
            out.update(state="now", left=0, free=0)
        else:
            out.update(state="after", free=out["round_left"])
    return out


def safe(v, needs):
    """True when a restart or upgrade that wants this many free seconds can start now."""
    if not v or v["state"] in ("wait", "now"):
        return False
    if v["state"] == "noseat":
        return True
    if v["state"] == "after" and v["block"] is None and not v["missed"]:
        return False  # your block is not on the chain yet; the forger may still have to send it again
    return v["free"] >= needs


def after_slot_works(v, needs):
    """True when the time after your coming slot is long enough, so that waiting for it is the answer."""
    return bool(v and v["state"] in ("before", "now") and (v["seats"] - v["mine"]) * 8 >= needs)


def clock_text(sec):
    return f"{sec // 60}:{sec % 60:02d}"


def by_day(missed, now, days=DAYS):
    """[(midnight, end, [missed times])] for today and the days before it, oldest first, in local time."""
    out = []
    lt = time.localtime(now)
    for back in range(days - 1, -1, -1):
        a = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - back, 0, 0, 0, 0, 0, -1))
        b = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - back + 1, 0, 0, 0, 0, 0, -1))
        out.append((a, b, [t for t in missed if a <= t < b]))
    return out


# ---------------------------------------------------------------- background reader

class Feed(threading.Thread):
    """Reads the running round about once per slot while wanted() is true. on_change() after each answer."""

    def __init__(self, address, wanted, on_change=None, ask=ask, cache=None, ledger=None):
        super().__init__(daemon=True)
        self.address, self.wanted, self.on_change, self.ask = address, wanted, on_change, ask
        self.snap = {}
        self.stop_ev = threading.Event()
        self.wake = threading.Event()
        self.history_at = 0
        self.history_block = None
        self.new_ledger, self.ledger = ledger, None    # address -> node_rewards.Ledger
        self.ledger_at = self.filled_at = 0
        self.ledger_block = None
        self.cache = cache     # file for day_counts: finished days need not be asked again after a start
        self.day_counts = {}   # (address, midnight) -> own blocks of a finished day
        try:
            self.day_counts = {(a, t): n for a, t, n in json.loads(cache.read_text("utf-8"))} if cache else {}
        except (OSError, ValueError, TypeError):
            pass

    def stop(self):
        self.stop_ev.set()
        self.wake.set()

    def run(self):
        fails = 0
        while not self.stop_ev.is_set():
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
        """Seconds until 3 s into the next slot, when its block is normally there."""
        ck, t = self.snap["clock"], time.time() + self.snap["offset"]
        return max(1.0, ck.start(ck.slot(t) + 1) + 3 - t)

    def step(self):
        addr = self.address() or ""
        s = dict(self.snap)
        s.pop("error", None)
        if addr != s.get("address"):
            for k in ("own", "missed", "counts", "earned", "filled"):
                s.pop(k, None)
            s["address"], self.history_at, self.ledger_at, self.filled_at = addr, 0, 0, 0
            self.ledger = self.new_ledger(addr) if addr and self.new_ledger else None
        st, date = self.ask(RELAY, "/network/status")
        now = time.time()
        off = (date - now) if date else 0
        s["offset"] = off if abs(off) > 2 else 0   # the Date header has whole seconds: ignore small differences
        meta, tip_t = st["metadata"], st["current_block_timestamp"] / 1000
        if not s.get("clock"):
            conf, _ = self.ask(RELAY, "/network/configuration")
            s["clock"] = Clock(conf["epoch_unix"], (conf.get("milestone") or {}).get("blockTime") or 8)
            m = conf.get("milestone") or {}
            s["reward"] = m.get("reward.tiers"), sum(d.get("basisPoints", 0) for d in m.get("donations") or [])
        ck = s["clock"]
        ck.seats = meta.get("seats") or ck.seats
        ck.shift = meta["round"] - ck.slot(tip_t) // ck.seats
        s.update(tip_slot=ck.slot(tip_t), tip_height=st["current_block_identifier"]["index"],
                 final=meta.get("finalized_height") or 0)
        rnd = ck.round(ck.slot(now + s["offset"]))
        if s.get("order_round") != rnd:
            r, _ = self.ask(RELAY, "/round/validators")
            order = [None] * ck.seats
            for v in r["validators"]:
                order[v["forging_position"]] = v["address"]
            s.update(order=order, order_round=r["round"],
                     ranks={v["address"]: v.get("rank") for v in r["validators"]})
        page, _ = self.ask(INDEXER, "/search/blocks", {"limit": ck.seats + 10})
        s["made"] = {ck.slot(b["timestamp"] / 1000): b["block_identifier"]["index"] for b in page["blocks"]}
        s["made_to"] = max(s["made"], default=-1)
        s["at"] = time.time()
        self.snap = s
        if self.on_change:
            self.on_change()   # the countdown does not wait for the history
        if addr:
            own = next((b for b in page["blocks"] if b["producer"] == addr), None)
            newest = own["block_identifier"]["index"] if own else self.history_block
            if newest != self.history_block or time.time() - self.history_at > HISTORY_EVERY:
                try:
                    self.history(addr, ck)
                    self.history_block = newest
                except Exception as e:  # noqa: BLE001  the countdown works without the history
                    self.history_at = time.time() - HISTORY_EVERY + 60
                    self.snap = {**self.snap, "history_error": str(e)}
            if self.ledger:
                try:
                    self.rewards(addr, newest)
                except Exception:  # noqa: BLE001  the last sums stay; the next step goes on
                    pass

    def rewards(self, addr, newest):
        """What the validator earned: a few seconds per step until every block is counted."""
        led, now = self.ledger, time.time()
        try:
            if not led.whole or newest != self.ledger_block or now - self.ledger_at > HISTORY_EVERY:
                led.read(self.snap["final"])
                if led.whole:
                    self.ledger_block, self.ledger_at = newest, now
        finally:
            self.snap = {**self.snap, "earned": led.sums(time.time())}
        if now - self.filled_at > 3600:
            w = self.ask(INDEXER, "/validator/reliability", {"validator_identifier": {"address": addr}, "windows": [30]})[0]
            w = w["windows"][0]
            slots = w["produced"] + w["missed"]
            self.snap = {**self.snap, "filled": w["produced"] / slots if slots else None}
            self.filled_at = now

    def history(self, addr, ck):
        """Own blocks and missed slots of the shown days."""
        days = by_day([], time.time())
        since = int(days[0][0] * 1000)
        who = {"validator_identifier": {"address": addr}}
        own, _ = self.ask(INDEXER, "/search/blocks", {**who, "min_time_ms": since, "limit": 6})
        counts, known = [], len(self.day_counts)
        for a, b, _m in days:
            n = self.day_counts.get((addr, a))
            if n is None:
                n = self.ask(INDEXER, "/search/blocks", {**who, "min_time_ms": int(a * 1000),
                                                         "max_time_ms": int(b * 1000) - 1, "limit": 1})[0]["total_count"]
                if b < time.time() - 1800:   # long over: its blocks are final
                    self.day_counts[addr, a] = n
            counts.append(n)
        if self.cache and len(self.day_counts) != known:
            self.day_counts = {k: n for k, n in self.day_counts.items() if k[1] >= days[0][0]}
            try:
                self.cache.write_text(json.dumps([[*k, n] for k, n in self.day_counts.items()]), "utf-8")
            except OSError:
                pass
        missed, offset = [], 0
        while offset is not None and offset < 1000:
            m, _ = self.ask(INDEXER, "/search/missed-slots", {**who, "min_time_ms": since, "limit": 100,
                                                              "offset": offset})
            missed += [x["time_ms"] / 1000 for x in m["missed_slots"]]
            offset = m.get("next_offset")
        self.snap = {**self.snap, "history_error": None, "counts": counts, "missed": sorted(missed),
                     "own": [(b["timestamp"] / 1000, b["round"], b["block_identifier"]["index"]) for b in own["blocks"]]}
        self.history_at = time.time()
