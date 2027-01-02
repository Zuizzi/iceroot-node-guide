#!/usr/bin/env python3
"""IceRoot Node Tool - automatic rewards for the voters of a validator. Standard library only, no GUI code.

This file works in two places. The apps use it for the preview and the texts. On the relay's server a systemd timer
runs it every 5 minutes (`node_payout.py run`, installed by node_payout_setup.py), so payouts need no PC or phone.

The chain only records the share that a validator declares and pays nobody. The public indexer measures what each voter
should get for a reward day and what arrived (heartwood-core docs/spec/indexer.md, section 6). This pays exactly the
difference, so a payment made by hand or by an earlier run is not made again:
 - amounts are the indexer's own, and only when they add up to its total for the day;
 - a signed transaction is written to disk before it is sent. Until each one is final, or its nonce was used by another
   final transaction, only these same bytes are sent again and nothing new is signed;
 - nothing is sent above the daily limit, or when the wallet cannot pay everyone.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

RELAY = "https://api-testnet.iceroot.com/api"
INDEXER = "https://api-testnet.iceroot.com/indexer/api"
NETWORK = {"blockchain": "iceroot", "network": "testnet"}
EPOCH = 1797012000          # 11 Dec 2026 18:00 UTC: reward days start at this time of the day
DAY = 86400
ROOT = 10 ** 18
UNIT = "tROOT"              # what the texts call it; the API says ROOT (node_net.py has the apps' names, this file runs alone)
LINES = 256                 # recipients in one transaction
MAX_FEE = ROOT              # for one transaction; 256 recipients cost about 0.2 ROOT
LAST_MINUTES = 120          # a payout must start at least this long before the day's payment window closes
STALE = 30 * 60             # seconds without a run after which the apps say so
ALERT = "100"               # tell the owner when the wallet holds less than this, unless the settings say another amount
DATA = Path("/var/lib/node-payout")
SIGNER = "/usr/local/lib/node-payout/payout-signer"


class ApiError(Exception):
    pass


class Problem(Exception):
    """Something the owner has to know. key: a short name, text: a sentence."""

    def __init__(self, key, text):
        super().__init__(text)
        self.key, self.text = key, text


def ask(base, path, body=None, timeout=40, tries=5):
    """POST to the API. Waits and tries again when it is busy or the connection fails."""
    req = urllib.request.Request(base + path, data=json.dumps({"network_identifier": NETWORK, **(body or {})}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "node-tool"})
    for n in range(1, tries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            text = e.read()
            if e.code == 422:       # a refused transaction: the answer says why
                return json.loads(text)
            if e.code not in (429, 500, 502, 503, 504) or n == tries:
                raise ApiError(f"{path}: HTTP {e.code} {text[:200].decode('utf-8', 'replace')}") from e
        except (OSError, ValueError) as e:
            if n == tries:
                raise ApiError(f"{path}: {e}") from e
        time.sleep(3 * n)


def pages(ask, base, path, key, body):
    """Every row of a list, in order."""
    rows, offset = [], 0
    while offset is not None:
        page = ask(base, path, {**body, "limit": 100, "offset": offset})
        rows += page[key]
        offset = page.get("next_offset")
    return rows


# ---------------------------------------------------------------- amounts, fees and times

def amount(units, places=2):
    """Base units as text: 92.41. Small amounts keep enough digits to be seen."""
    x = units / ROOT
    return f"{x:,.{places}f}" if not units or x >= 0.1 ** places else f"{x:.6f}"


def units(text):
    """An amount from the settings in base units."""
    return int(float(text) * 10 ** 6) * 10 ** 12


def held(balance):
    """The native coin in an answer of /account/balance, in base units."""
    return next((int(x["value"]) for x in balance["balances"] if x["currency"]["symbol"] == "ROOT"
                 and not int(x["currency"]["metadata"]["asset_id"], 16)), 0)


def fee(outputs, fees, memo=0, first=False):
    """Fee of one transfer in base units (heartwood-core docs/spec/fees.md). first: it carries the account's key."""
    size = 64 + memo + 34 + 48 * outputs + 3316 + (1952 if first else 0)
    return (fees["transfer"] + (max(0, size - fees["witness_allowance"]) + 1) // 2) * int(fees["min_fee"])


def fee_rates(ask):
    f = ask(RELAY, "/network/fees")["fees"]
    return {"min_fee": f["min_fee"], "witness_allowance": f["witness_allowance"]["ml-dsa-65"], "transfer": f["add_on_bytes"]["TRANSFER"]}


def fee_sum(outputs, fees, memo=0, first=False):
    """(fee of paying this many voters, number of transactions)"""
    sizes = [min(LINES, outputs - i) for i in range(0, outputs, LINES)]
    return sum(fee(n, fees, memo, first and not i) for i, n in enumerate(sizes)), len(sizes)


def last_end(now):
    """End of the newest finished reward day."""
    return EPOCH + int(now - EPOCH) // DAY * DAY


def pay_at(end, minute):
    """When the payout for a day that ended at end starts. minute: minutes after midnight UTC."""
    return end + (minute * 60 - end % DAY) % DAY


def minute_ok(minute):
    """Whether a payout at this time (minutes after midnight UTC) has enough time before the window closes."""
    return pay_at(EPOCH, minute) - EPOCH <= DAY - LAST_MINUTES * 60


def minute_of(text, now=None):
    """'20:00' in this device's time -> minutes after midnight UTC. ValueError says what is wrong."""
    try:
        h, m = (int(x) for x in text.strip().split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError
    except ValueError:
        raise ValueError("Write the time like 20:00.") from None
    t = time.localtime(now)
    u = time.gmtime(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1)))
    return u.tm_hour * 60 + u.tm_min


def local(minute, now=None):
    """Minutes after midnight UTC as this device's time of day."""
    now = time.time() if now is None else now
    return time.strftime("%H:%M", time.localtime(int(now) // DAY * DAY + minute * 60))


# ---------------------------------------------------------------- what the chain says

def terms(ask, validator):
    """(terms in force or None, newest declaration or None)"""
    got = ask(INDEXER, "/validator/terms", {"validator_identifier": {"address": validator}, "limit": 100})
    rows = got["terms"]
    if got.get("next_offset") is not None:
        rows = pages(ask, INDEXER, "/validator/terms", "terms", {"validator_identifier": {"address": validator}})
    return got.get("in_force"), rows[-1] if rows else None


def declared(force, newest):
    """The answer of terms() as the status keeps it."""
    return newest and {
        "share_bp": newest["share_basis_points"], "days": newest["interval_days"], "wallet": newest["payout_address"],
        "from": newest["effective_from_ms"] // 1000, "now_bp": force and force["share_basis_points"]}


def estimate(ask, validator, share_bp, now, say=lambda _t: None):
    """What the newest finished reward day would have paid at this share, spread by today's votes. Reads only."""
    who, end = {"validator_identifier": {"address": validator}}, last_end(now)
    say("Reading your blocks of the last finished reward day...")
    blocks = pages(ask, INDEXER, "/search/blocks", "blocks", {**who, "min_time_ms": (end - DAY) * 1000, "max_time_ms": end * 1000 - 1})
    say("Reading your voters...")
    voters = [(v["address"], int(v["weight"])) for v in pages(ask, RELAY, "/validator/voters", "voters", who) if v["counts"]]
    pool, weight = sum(int(b["forger_payout"]) for b in blocks), sum(w for _a, w in voters)
    owed = pool * share_bp // 10000
    lines = [(a, x) for a, w in voters if (x := owed * w // weight if weight else 0)]
    cost, txs = fee_sum(len(lines), fee_rates(ask), 24)
    return {"start": end - DAY, "end": end, "blocks": len(blocks), "pool": pool, "share_bp": share_bp, "owed": owed,
            "lines": sorted(lines, key=lambda x: -x[1]), "fee": cost, "txs": txs}


def estimate_text(e):
    """The preview as lines of text."""
    day = time.strftime("%d %b %H:%M", time.localtime(e["start"])), time.strftime("%d %b %H:%M", time.localtime(e["end"]))
    out = [f"Preview for the reward day {day[0]} to {day[1]}. Nothing is sent.",
           f"   Your validator earned {amount(e['pool'])} {UNIT} with {e['blocks']} blocks",
           f"   {e['share_bp'] / 100:g}% for the voters: {amount(e['owed'])} {UNIT}",
           f"   {len(e['lines'])} voters in {e['txs']} transaction{'' if e['txs'] == 1 else 's'}, network fees {amount(e['fee'])} {UNIT}",
           f"   From the payout wallet: {amount(e['owed'] + e['fee'])} {UNIT}"]
    if e["lines"]:
        out += ["   Largest:"] + [f"      {a[:12]}...{a[-6:]}  {amount(x, 4)} {UNIT}" for a, x in e["lines"][:10]]
        out.append(f"   Smallest: {amount(e['lines'][-1][1], 4)} {UNIT}")
    return out + ["   Amounts for each voter are estimates from today's votes. The real payout uses the votes of the whole day."]


# ---------------------------------------------------------------- the status, for the apps

def status(d):
    """The payout status inside a relay's answer (node_ops.parse_status), or None when payouts are not set up there."""
    try:
        s = json.loads((d or {}).get("payout") or "")
        return s if isinstance(s, dict) and s.get("wallet") else None
    except ValueError:
        return None


def problem(s, now):
    """(key, sentence) of what the owner has to do, or None."""
    if not s:
        return None
    if now - s["at"] > STALE:
        return "stale", "The voter payouts on the relay have not run for more than half an hour."
    bad = s.get("problem")
    fits = s.get("terms") and s["terms"]["wallet"] == s["wallet"]
    # "low" is the fixed warning of version 2.6.0, now low() below. A declaration can be newer than the last run.
    if bad and bad[0] != "low" and not (bad[0] == "address" and fits):
        return tuple(bad)
    last = (s.get("days") or [{}])[-1]
    if last.get("state") == "missed" and now - last["end"] < 3 * DAY:
        return "missed", "The last voter payout did not go out in time. " + last.get("text", "")
    return None


def low(s):
    """A sentence when payouts are sent and the wallet holds less than the amount in the settings (0: never), or ""."""
    if not s or s["mode"] != "live" or s.get("balance") is None:
        return ""
    limit, left = s.get("alert", ALERT), s.get("payouts_left")
    if int(s["balance"]) >= units(limit):
        return ""
    return (f"The payout wallet holds {amount(int(s['balance']))} {UNIT}, less than the {float(limit):,g} {UNIT} you set."
            + ("" if left is None else f" That is enough for about {left:g} payouts.") + " Top it up.")


def look(ask, s):
    """What may have changed since the relay's last run: the wallet's balance and the declared share, from the public API."""
    got = ask(RELAY, "/account/balance", {"account_identifier": {"address": s["wallet"]}})
    return {"balance": str(held(got)), "terms": declared(*terms(ask, s["validator"]))}


def newer(s, seen):
    """The status with what look() found after it was written. seen: (time, answer of look) or None."""
    if not s or not seen or seen[0] <= s["at"]:
        return s
    new = {**s, **seen[1]}
    if new["balance"] != s.get("balance"):
        new.pop("payouts_left", None)
    return new


def paid(old, new):
    """Texts for the days that became paid between two looks at the same relay."""
    if not old or not new:
        return []
    before = {d["start"] for d in old["days"] if d["state"] == "paid"}
    return [f"{amount(int(d['total']))} {UNIT} to {d['voters']} voters" for d in new["days"]
            if d["state"] == "paid" and d["start"] not in before and int(d["total"])]


# ---------------------------------------------------------------- the payout itself

def write(path, data, mode=0o600):
    """Replace a file in one step and wait until it is on the disk."""
    new = path.with_name(path.name + ".new")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), mode)
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, path)
    d = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(d)
    finally:
        os.close(d)


def read(path, default):
    """The content of a file; default only when there is none. A damaged file is an error, never a fresh start."""
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default


class Payout:
    """One look at the chain, and one step towards paid voters. conf: validator, wallet, mode (off, preview, live),
    minute (UTC), limit (ROOT for one reward day), alert (ROOT, for the apps)."""

    def __init__(self, conf, data, ask, sign, now=time.time, say=print):
        self.c, self.data, self.ask, self.sign, self.now, self.say = conf, data, ask, sign, now, say
        self.s = read(data / "state.json", {"days": {}, "pending": None})
        self.who = {"validator_identifier": {"address": conf["validator"]}}
        self.relays = [conf["relay"], RELAY] if conf.get("relay") else [RELAY]
        self.out = {}

    def save(self):
        write(self.data / "state.json", self.s)

    def run(self):
        """Do what is due and leave the result in status.json, which everyone on the server may read."""
        problem = None
        try:
            self.step()
        except Problem as e:
            problem = [e.key, e.text]
        except (ApiError, KeyError) as e:
            # the next run tries again; it is a problem when the day's payout is late because of it
            self.say(f"!! {type(e).__name__}: {e}")
            fails = self.s["fails"] = self.s.get("fails", 0) + 1
            if fails >= 6:
                problem = ["api", f"The IceRoot API has not given usable answers for {fails} checks: {e}"]
        else:
            self.s["fails"] = 0
        self.save()
        if problem:
            self.say("!! " + problem[1])
        self.out.pop("reading", None)
        self.report(problem)
        return problem

    def report(self, problem=None):
        days = sorted(self.s["days"].items(), key=lambda x: int(x[0]))[-14:]
        write(self.data / "status.json", {
            "at": int(self.now()), "mode": self.c["mode"], "wallet": self.c["wallet"], "validator": self.c["validator"],
            "minute": self.c["minute"], "limit": self.c["limit"], "alert": self.c.get("alert", ALERT), "problem": problem, "sending": bool(self.s["pending"]),
            "days": [{"start": int(k), **d} for k, d in days], **self.out}, 0o644)

    def step(self):
        now = self.now()
        self.out["balance"] = str(self.balance()[0])
        if self.s["pending"] and not self.settle():
            return
        if self.c["mode"] == "off":
            return
        force, newest = terms(self.ask, self.c["validator"])
        self.out["terms"] = declared(force, newest)
        self.pay(now, force)
        # said last: a day under the terms before this declaration is still paid
        if newest and newest["payout_address"] != self.c["wallet"]:
            raise Problem("address", "Your declared payout address is not this payout wallet. Payments from here would not count. "
                          "Declare the wallet's address in the Desktop Wallet, under Validator profile.")
        self.look_ahead(now)

    def pay(self, now, force):
        end = last_end(now)
        if not force or now < pay_at(end, self.c["minute"]) or self.s.get("checked") == [end, self.c["mode"]]:
            return
        for iv in self.intervals():
            self.day(iv)
            if self.s["pending"]:
                return
        self.s["checked"] = [end, self.c["mode"]]

    # ------------------------------------------------------------ reading
    def relay(self, path, body=None):
        """The server's own relay, or the public one while that is down or not synced."""
        for base in self.relays[:-1]:
            try:
                if self.ask(base, "/network/status", timeout=10, tries=1)["sync_status"]["synced"]:
                    return self.ask(base, path, body, tries=2)
            except ApiError as e:
                self.say(f"   own relay: {e}")
        return self.ask(self.relays[-1], path, body)

    def balance(self):
        """(ROOT in base units, confirmed nonce, highest nonce that waits in the pool)"""
        d = self.relay("/account/details", {"account_identifier": {"address": self.c["wallet"]}})
        b = self.relay("/account/balance", {"account_identifier": {"address": self.c["wallet"]}})
        return held(b), int(d["nonce"]), int(d["mempool_nonce"])

    def final(self):
        """(last final height of the indexer, its block's time)"""
        h = self.ask(INDEXER, "/network/status")["metadata"]["finalized_height"]
        b = self.ask(INDEXER, "/search/blocks", {"min_block": h, "max_block": h, "limit": 1})["blocks"][0]
        return h, b["timestamp"] // 1000

    def intervals(self):
        """The ended reward periods whose payment window is open, oldest first."""
        got = self.ask(INDEXER, "/validator/sharing", {**self.who, "limit": 5})["intervals"]
        for iv in got:
            key = str(iv["start_ms"] // 1000)
            day = self.s["days"].get(key)
            if iv["state"] == "closed" and day and day["state"] not in ("paid", "missed", "preview"):
                day["state"] = "missed"
                day["text"] = f"{amount(int(iv['shortfall']))} {UNIT} did not reach your voters in time."
        mine = [iv for iv in got if iv["state"] == "settling" and iv["terms"]["payout_address"] == self.c["wallet"]]
        return sorted(mine, key=lambda iv: iv["start_ms"])

    def lines(self, iv):
        """{voter: [expected, received]} of a period, in base units. About 0.4 seconds for each voter, so what was read is
        kept; it is read again when payments have arrived since."""
        start, want = iv["start_ms"] // 1000, int(iv["expected"])
        path = self.data / "lines.json"
        kept = read(path, {})
        if kept.get("start") != start or kept.get("expected") != want or kept.get("credited") != iv["credited"]:
            kept = {"start": start, "expected": want, "credited": iv["credited"], "lines": {}}
        rows = kept["lines"]
        self.out["reading"] = True      # this can take minutes
        self.report()
        try:
            todo = [v["address"] for v in pages(self.ask, RELAY, "/validator/voters", "voters", self.who)]
            for more in (lambda: todo, self.past_voters):   # who left during the day is found in the old votes
                for a in more():
                    if sum(r[0] for r in rows.values()) >= want:
                        break
                    if a not in rows:
                        got = self.ask(INDEXER, "/validator/sharing", {**self.who, "voter": a, "limit": 5})["intervals"]
                        one = next(x for x in got if x["start_ms"] == iv["start_ms"])
                        if int(one["expected"]) != want or one["credited"] != iv["credited"]:
                            raise ApiError("the day's figures changed while they were read")
                        rows[a] = [int(one["voter"]["expected"]), int(one["voter"]["credited"])]
        finally:
            write(path, kept)
        if sum(r[0] for r in rows.values()) != want:
            raise Problem("sum", "The voters' parts do not add up to the day's total of the indexer, so nothing was sent.")
        return rows

    def past_voters(self):
        votes = pages(self.ask, INDEXER, "/search/votes", "votes", self.who)
        return dict.fromkeys(v["voter"] for v in votes)

    def look_ahead(self, now):
        """When the next payout comes, and how many more the wallet can pay."""
        t = self.out.get("terms")
        if t:
            span = t["days"] * DAY
            end = t["from"] + max(0, int(now - t["from"]) // span) * span
            if end == t["from"] or self.s.get("checked", [0])[0] >= end:
                end += span
            self.out["next"] = pay_at(end, self.c["minute"])
        paid = [int(d["total"]) + int(d["fee"]) for d in self.s["days"].values() if int(d["total"])]
        if paid and self.c["mode"] == "live":
            self.out["payouts_left"] = round(int(self.out["balance"]) / max(paid[-3:]), 1)

    # ------------------------------------------------------------ one reward period
    def day(self, iv):
        key, live = str(iv["start_ms"] // 1000), self.c["mode"] == "live"
        old = self.s["days"].get(key, {})
        if old.get("state") == "paid" or old.get("state") == "preview" and not live:
            return
        height, at = self.final()
        if at < iv["end_ms"] // 1000:
            raise ApiError("the end of the reward day is not final yet")
        rows = self.lines(iv)
        due = sorted((a, e - c) for a, (e, c) in rows.items() if e > c and a != self.c["wallet"])
        total, fees = sum(x for _a, x in due), fee_rates(self.ask)
        balance, nonce, waiting = self.balance()
        self.out["balance"] = str(balance)
        memo = "voter rewards " + time.strftime("%Y-%m-%d", time.gmtime(iv["start_ms"] / 1000))
        cost, txs = fee_sum(len(due), fees, len(memo), nonce == 0)
        before = old if old.get("sent") else {}
        day = self.s["days"][key] = {
            "state": "due", "end": iv["end_ms"] // 1000, "pool": iv["pool"], "share_bp": iv["terms"]["share_basis_points"],
            "voters": max(len(due), before.get("voters", 0)), "total": str(total + int(before.get("sent", 0))),
            "fee": str(cost + int(before.get("sent_fee", 0))), "txs": txs + before.get("txs", 0) if before else txs,
            **{k: before[k] for k in ("sent", "sent_fee", "ids") if k in before}}
        if not total:
            day.update(state="paid" if live else "preview", at=int(self.now()), voters=before.get("voters", len(rows)))
            if not before and live:
                day["text"] = "Nothing was left to pay."
            return
        if not live:
            day.update(state="preview", at=int(self.now()))
            self.say(f"   preview: {amount(total)} {UNIT} to {len(due)} voters, fees {amount(cost)} {UNIT}. Nothing sent.")
            return
        limit = units(self.c["limit"]) * iv["terms"]["interval_days"]
        if int(day["total"]) > limit:
            raise Problem("limit", f"The payout of {amount(int(day['total']))} {UNIT} is above your limit of {amount(limit)} {UNIT}, so "
                          "nothing was sent. Raise the limit if the amount is right.")
        if int(iv["credited"]) + total > int(iv["owed"]):
            raise Problem("sum", "The payout would be more than the share of the day's rewards, so nothing was sent.")
        if balance < total + cost:
            raise Problem("balance", f"The payout wallet holds {amount(balance)} {UNIT} and this payout needs {amount(total + cost)} {UNIT}. "
                          f"Nothing was sent. Add at least {amount(total + cost - balance + ROOT // 100)} {UNIT} before "
                          f"{time.strftime('%d %b %H:%M UTC', time.gmtime(2 * iv['end_ms'] // 1000 - iv['start_ms'] // 1000))}.")
        if waiting > nonce:
            raise ApiError("another transaction of the payout wallet is on its way")
        out = []
        for i in range(0, len(due), LINES):
            part = due[i:i + LINES]
            tx = self.sign({"nonce": nonce + 1 + len(out), "memo": memo, "max_fee": str(MAX_FEE), "fees": fees,
                            "outputs": [[a, str(x)] for a, x in part]})
            out.append({**tx, "sum": str(sum(x for _a, x in part)), "voters": len(part), "state": "signed"})
        self.s["pending"] = {"day": key, "txs": out}
        day["state"] = "sending"
        self.save()                 # before anything is sent
        self.say(f">> Paying {amount(total)} {UNIT} to {len(due)} voters in {len(out)} transactions")
        self.submit()

    # ------------------------------------------------------------ sending, and waiting until it is final
    def submit(self, there=()):
        """Send every transaction that is not on the chain (there: ids that are). The same bytes each time: one nonce is used once."""
        for tx in self.s["pending"]["txs"]:
            if tx["state"] != "signed" or tx["id"] in there:
                continue
            got = self.relay("/transaction/submit", {"transactions": [{"signed_transaction": tx["hex"]}]})
            bad = [x["error"].get("details", {}).get("refusal", "refused") for x in got.get("invalid", [])]
            bad = [b for b in bad if b not in ("already_in_pool", "already_confirmed")]
            self.say(f"   {tx['id'][:16]}... {bad[0] if bad else 'sent'}")
            if bad and bad[0] != "bad_nonce":
                raise Problem("refused", f"The network refused a payment ({bad[0]}). It is tried again every 5 minutes."
                              + (" Top up the payout wallet." if bad[0] == "insufficient_balance" else ""))

    def settle(self):
        """Look where the sent transactions are. True when none is open any more."""
        p = self.s["pending"]
        height, _at = self.final()
        # the nonce at the final height is read first: a transaction that used it up to there is then found below
        got = self.ask(INDEXER, "/account/balance", {"account_identifier": {"address": self.c["wallet"]},
                                                     "block_identifier": {"index": height}})
        nonce = int(got["metadata"]["nonce"])
        there = set()
        for tx in p["txs"]:
            if tx["state"] != "signed":
                continue
            hit = self.ask(INDEXER, "/search/transactions", {"transaction_identifier": {"hash": tx["id"]}, "limit": 1})["transactions"]
            if hit:
                there.add(tx["id"])
                if hit[0]["block_identifier"]["index"] <= height:
                    tx["state"] = "final"
            elif nonce >= tx["nonce"]:
                # Another transaction of this wallet took its place, so this one can never count. Seen twice to be sure.
                tx["gone"] = tx.get("gone", 0) + 1
                if tx["gone"] > 1:
                    tx["state"] = "void"
        self.save()
        if any(tx["state"] == "signed" for tx in p["txs"]):
            self.say(f"   {sum(tx['state'] == 'final' for tx in p['txs'])} of {len(p['txs'])} payments are final")
            self.submit(there)
            return False
        done = [tx for tx in p["txs"] if tx["state"] == "final"]
        day = self.s["days"].setdefault(p["day"], {"total": "0", "fee": "0", "voters": 0, "txs": 0})
        day["sent"] = str(int(day.get("sent", 0)) + sum(int(t["sum"]) for t in done))
        day["sent_fee"] = str(int(day.get("sent_fee", 0)) + sum(int(t["fee"]) for t in done))
        day["ids"] = day.get("ids", []) + [t["id"] for t in done]
        whole = len(done) == len(p["txs"])
        day.update(state="paid" if whole else "due", at=int(self.now()))
        if whole:
            day.update(total=day["sent"], fee=day["sent_fee"], txs=len(day["ids"]))
            self.say(f">> Paid {amount(int(day['sent']))} {UNIT} to {day['voters']} voters, all final")
        else:
            self.s.pop("checked", None)     # what is missing is worked out from the chain again
        self.s["pending"] = None
        self.save()
        return True


def signer(key, secret, program=SIGNER):
    """sign(request) with the wallet's key file. Raises Problem when it does not open or does not sign."""
    def go(request):
        r = subprocess.run([program, "sign", str(key), str(secret)], input=json.dumps(request), capture_output=True, text=True,
                           timeout=120)
        if r.returncode:
            raise Problem("signer", "The payout wallet could not sign: " + r.stderr.strip()[:300])
        return json.loads(r.stdout)
    return go


def main():
    import fcntl
    import signal
    if sys.argv[1:] != ["run"]:
        sys.exit("usage: node_payout.py run")
    signal.signal(signal.SIGTERM, lambda *_a: sys.exit(1))      # a stop keeps what was read so far
    with open(DATA / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("another run is at work")
        given = Path(os.environ["CREDENTIALS_DIRECTORY"])        # systemd hands over these three root-only files
        Payout(json.loads((given / "config").read_text("utf-8")), DATA, ask, signer(given / "wallet", given / "secret")).run()


if __name__ == "__main__":
    main()
