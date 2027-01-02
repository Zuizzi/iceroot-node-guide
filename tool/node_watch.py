"""IceRoot Node Tool - status history, alert rules and the background watcher (no GUI code)."""
import csv
import json
import re
import threading
import time
from pathlib import Path

import node_forger as forger
import node_net as net
import node_ops as ops
import node_payout as payout
from node_net import UNIT

FIELDS = ["ts", "active", "api", "synced", "height", "netheight", "peers_ok", "peers_total", "disk"]
BEHIND_BLOCKS = 50        # alert when the network is this many blocks ahead
UNSYNCED_CHECKS = 3       # ... or when the node reports "not synced" this many checks in a row
UNREACHABLE_CHECKS = 2    # alert after this many failed connections in a row
RELEASE_EVERY = 6 * 3600  # seconds between GitHub release checks
KEEP_DAYS = 31
UNATTESTED_CHECKS = 2     # seated validator without a current attestation this many checks in a row
RANK_STEP = 5             # report a rank change of at least this many places
BAD_STATUS = ("jailed", "banned", "inactive", "suspended", "removed")

DEFAULT_ALERTS = {"enabled": False, "interval": 5, "behind": True, "disk": True, "release": True,
                  "disk_pct": 90, "tray": True, "autostart": False, "validator": False,
                  "auto_drop": True}


# ---------------------------------------------------------------- node profiles

def node_name(n):
    return n.get("name") or f"{n['user']}@{n['host']}" + (f":{n['port']}" if int(n.get("port", 22)) != 22 else "")


def migrate(cfg):
    """Older configs had one host/port/user; turn that into the first saved node."""
    cfg.setdefault("nodes", [])
    cfg.setdefault("alerts", {})
    for k, v in DEFAULT_ALERTS.items():
        cfg["alerts"].setdefault(k, v)
    if not cfg["nodes"] and cfg.get("host") and cfg.get("user"):
        n = {"host": cfg["host"], "port": int(cfg.get("port", 22)), "user": cfg["user"],
             "key": cfg.get("key"), "watch": True}
        n["name"] = node_name(n)
        cfg["nodes"].append(n)
        cfg["current"] = n["name"]
    return cfg


def role(n):
    return (n or {}).get("role") or "relay"


def upsert_node(cfg, host, port, user, key, watch=True, name=None, **extra):
    """Add or update a saved node. extra: role ('relay' or 'forger') and, for a forger, relay (the
    relay's node name), address (validator), link ('wireguard' or 'public'); network."""
    extra["network"] = net.need(extra.get("network")).key
    for n in cfg["nodes"]:
        if (n["host"], int(n["port"]), n["user"]) == (host, int(port), user):
            n.update(key=key, **extra)
            cfg["current"] = n["name"]
            return n
    n = {"host": host, "port": int(port), "user": user, "key": key, "watch": watch, **extra}
    n["name"] = name or node_name(n)
    cfg["nodes"].append(n)
    cfg["current"] = n["name"]
    return n


# ---------------------------------------------------------------- history

def history_path(n) -> Path:
    d = ops.app_dir() / "history"
    d.mkdir(exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{n['user']}@{n['host']}_{n['port']}")
    return d / f"{safe}.csv"


def peers_split(text):
    m = re.search(r"(\d+) of (\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else ("", "")


def record(n, d, ts=None):
    """Append one status check (parsed by ops.parse_status, or None when unreachable)."""
    p = history_path(n)
    ts = int(ts or time.time())
    if d is None:
        row = [ts, 0, 0, "", "", "", "", "", ""]
    else:
        ok, total = peers_split(d.get("peers"))
        syn = d.get("synced")
        row = [ts, int(d.get("active") == "active"), int(bool(d.get("api_ok"))),
               "" if syn is None else int(bool(syn)), d.get("height") if d.get("height") is not None else "",
               d.get("netheight") or "", ok, total, d.get("disk") or ""]
    new = not p.exists()
    with p.open("a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(FIELDS)
        w.writerow(row)
    if p.stat().st_size > 2_000_000:
        prune(p)


def prune(p, keep_days=KEEP_DAYS):
    cut = time.time() - keep_days * 86400
    rows = [r for r in _read(p) if r["ts"] >= cut]
    with p.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for r in rows:
            w.writerow(["" if r[k] is None else r[k] for k in FIELDS])
    _cache.pop(p, None)


def _num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _rows(lines):
    out = []
    for r in csv.reader(lines):
        row = dict(zip(FIELDS, [_num(v) for v in r] + [None] * (len(FIELDS) - len(r))))
        if row["ts"]:    # the header has none
            out.append(row)
    return out


_cache = {}   # path -> (bytes read, rows): the screens ask often, and only the end of the file is new


def _read(p):
    done, rows = _cache.get(p, (0, []))
    try:
        size = p.stat().st_size
        if size < done:
            done, rows = 0, []
        if size > done:
            with p.open("rb") as f:
                f.seek(done)
                new = f.read()
            new = new[:new.rfind(b"\n") + 1]    # a line that is being written is read next time
            done, rows = done + len(new), rows + _rows(new.decode("utf-8", "replace").splitlines())
            _cache[p] = (done, rows)
    except OSError:
        return []
    return rows


def load(n, since=None):
    rows = _read(history_path(n))
    return [r for r in rows if since is None or r["ts"] >= since]


def disk_forecast(rows):
    """Days until the disk is full at the pace of the last 30 days, or None when it is not growing measurably."""
    pts = [(r["ts"], r["disk"]) for r in rows if r["disk"] is not None]
    if len(pts) < 2:
        return None
    days, grown = (pts[-1][0] - pts[0][0]) / 86400, pts[-1][1] - pts[0][1]
    return round((100 - pts[-1][1]) / (grown / days)) if days >= 5 and grown >= 2 else None


# ---------------------------------------------------------------- what happened

KEEP_EVENTS = 300
_events_lock = threading.Lock()   # nodes are checked side by side


def events_path() -> Path:
    return ops.app_dir() / "events.jsonl"


def add_event(node, level, title, text="", ts=None):
    """Remember one alert or finished action for the start screen."""
    p = events_path()
    line = json.dumps({"ts": int(ts or time.time()), "node": node, "level": level, "title": title, "text": text})
    with _events_lock:
        with p.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
        if p.stat().st_size > 200_000:
            p.write_text("\n".join(p.read_text("utf-8").splitlines()[-KEEP_EVENTS:]) + "\n", encoding="utf-8")


def last_events(count=6):
    """Newest first."""
    out = []
    try:
        lines = events_path().read_text("utf-8").splitlines()
    except OSError:
        return out
    for ln in reversed(lines):
        try:
            e = json.loads(ln)
            out.append({"ts": int(e["ts"]), "node": str(e["node"]), "level": str(e["level"]),
                        "title": str(e["title"]), "text": str(e.get("text") or "")})
        except (ValueError, KeyError, TypeError):
            continue
        if len(out) >= count:
            break
    return out


def summary(rows, interval_s=300):
    """Uptime share and basic facts for a range of rows."""
    if not rows:
        return {}
    up = sum(1 for r in rows if r["active"])
    hs = [r["height"] for r in rows if r["height"] is not None]
    return {"checks": len(rows), "uptime": 100.0 * up / len(rows), "first": rows[0]["ts"],
            "last": rows[-1]["ts"], "height_from": hs[0] if hs else None, "height_to": hs[-1] if hs else None,
            "down_checks": len(rows) - up}


# ---------------------------------------------------------------- alert rules

def problems(d, st, settings):
    """Current problems for one node. d = parsed status or None (unreachable). st = per-node counters."""
    out = {}
    if d is None:
        st["fails"] = st.get("fails", 0) + 1
        if st["fails"] >= UNREACHABLE_CHECKS:
            out["unreachable"] = "Cannot reach the server over SSH."
        else:
            out.update(st.get("problems", {}))  # one failed check: keep the previous state
            out.pop("unreachable", None)
        return out
    st["fails"] = 0
    if d.get("active") != "active":
        out["down"] = f"The relay service is {d.get('active') or 'not running'}."
    elif not d.get("api_ok") and not d.get("starting"):
        out["api"] = "The relay runs but its API does not answer."
    if d.get("genesis_ok") is False or d.get("chain_ok") is False:
        out["chain"] = "The node reports a different genesis hash or chain ID."
    act = d.get("activation")
    if act:
        out["upgrade"] = (f"{act.get('seats')} of {act.get('of')} delegates announce a network upgrade at height "
                          f"{act.get('height')} that this heartwood does not know. "
                          + ("The relay stops there until you upgrade it." if act.get("upgrade_required")
                             else "Check for a new release."))
    held = bool(act and act.get("upgrade_required"))
    if settings.get("behind", True) and d.get("api_ok") and not held:
        st["unsynced"] = 0 if d.get("synced") else st.get("unsynced", 0) + 1
        h, nh = d.get("height"), _num(d.get("netheight"))
        gap = (nh - h) if (isinstance(h, int) and nh is not None) else 0
        if gap > BEHIND_BLOCKS:
            out["behind"] = f"{gap} blocks behind the network (height {h}, network {nh})."
        elif st["unsynced"] >= UNSYNCED_CHECKS:
            out["behind"] = f"Not synced for {st['unsynced']} checks in a row (height {h})."
    ok, total = peers_split(d.get("peers"))
    if d.get("api_ok") and ok == 0 and total != "":
        out["peers"] = "No responsive peers."
    disk = _num(d.get("disk"))
    if settings.get("disk", True) and disk is not None and disk >= int(settings.get("disk_pct", 90)):
        out["disk"] = f"Disk {disk}% full."
    s = payout.status(d)
    pay, low = payout.problem(s, time.time()), payout.low(s)
    if pay:
        out["payout"] = pay[1]
    if low:
        out["payout_low"] = low
    return out


def forger_problems(d, st, settings):
    """Current problems of a forger node. d = parsed forger status or None (unreachable)."""
    out = {}
    if d is None:
        st["fails"] = st.get("fails", 0) + 1
        if st["fails"] >= UNREACHABLE_CHECKS:
            out["unreachable"] = "Cannot reach the forger server over SSH."
        else:
            out.update(st.get("problems", {}))
            out.pop("unreachable", None)
        return out
    st["fails"] = 0
    if d.get("active") != "active":
        out["fdown"] = f"The forger service is {d.get('active') or 'not running'}."
    if d.get("link") == "down":
        out["link"] = "The forger cannot reach its relay's P2P port."
    state, text = forger.signing_state(d)
    if state == "missing":
        out["record"] = ("The validator has no signing record and the forger will not sign. "
                         "Open the forger page > Fix first start.")
    if d.get("refuse") and "record" not in out:
        out["refuse"] = d["refuse"][:200]
    disk = _num(d.get("disk"))
    if settings.get("disk", True) and disk is not None and disk >= int(settings.get("disk_pct", 90)):
        out["disk"] = f"Disk {disk}% full."
    return out


TITLES = {"fdown": "Forger stopped", "link": "Forger lost its relay", "record": "No signing record",
          "refuse": "Forger refuses to sign", "forger": "Forger not attesting", "unreachable": "Server unreachable", "down": "Relay stopped", "api": "Relay not answering",
          "chain": "Wrong chain", "behind": "Relay falling behind", "peers": "No peers", "disk": "Disk almost full",
          "upgrade": "Heartwood upgrade needed", "payout": "Voter payouts need you",
          "payout_low": "Payout wallet is running low"}
RECOVERED = {"fdown": "Forger running again", "link": "Forger reaches its relay again",
             "record": "Signing record present", "refuse": "Forger signing again", "forger": "Forger attesting again", "unreachable": "Server reachable again", "down": "Relay running again",
             "api": "Relay answering again", "chain": "Chain check OK again", "behind": "Relay caught up",
             "peers": "Peers back", "disk": "Disk space OK again",
             "upgrade": "Heartwood knows the upgrade", "payout": "Voter payouts are fine again",
             "payout_low": "Payout wallet is filled up"}


def changes(old, new):
    """Notifications for problems that appeared or cleared since the last check."""
    out = []
    for k, msg in new.items():
        if k not in old:
            out.append(("bad", TITLES.get(k, k), msg))
    for k in old:
        if k not in new:
            out.append(("ok", RECOVERED.get(k, k), ""))
    return out


# ---------------------------------------------------------------- validator watch

def parse_validator_list(text):
    """Validators from the /validator/list answer (last JSON line of the output), or None."""
    for line in reversed((text or "").strip().splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, list):
            return d
        if isinstance(d, dict):
            for k in ("validators", "list", "items"):
                if isinstance(d.get(k), list):
                    return d[k]
            return []
    return None


def find_validator(items, address="", name=""):
    address, name = (address or "").strip(), (name or "").strip().lower()
    return next((v for v in items or [] if (address and v.get("address") == address)
                 or (name and v.get("name") == name)), None)


def validator_state(me):
    """Compact state of one /validator/list entry (None = not registered)."""
    if not me:
        return {"registered": False}
    rk = me.get("ranking") or {}
    att = me.get("attestation") or {}
    return {"registered": True, "name": me.get("name") or "", "address": me.get("address") or "",
            "status": me.get("status") or "", "height": me.get("registration_height"),
            "seated": bool(rk.get("seated")), "rank": _num(rk.get("rank")), "round": _num(rk.get("round")),
            "weight": (_num(rk.get("vote_weight")) or 0) / 1e18, "voters": _num(rk.get("voters")) or 0,
            "att_round": _num(att.get("round")) if att else None}


def attesting(cur):
    """True when a seated validator shows an attestation for the current or previous round."""
    if not cur.get("seated"):
        return True
    a, r = cur.get("att_round"), cur.get("round")
    return a is not None and (r is None or a >= r - 1)


def validator_events(prev, cur, st):
    """Notifications between two validator states, and the current problems ({'forger': text} or {})."""
    events, probs = [], {}
    if cur.get("registered") and cur.get("seated"):
        st["unatt"] = 0 if attesting(cur) else st.get("unatt", 0) + 1
        if st["unatt"] >= UNATTESTED_CHECKS:
            probs["forger"] = (f"Seated in round {cur.get('round')} but no attestation for {st['unatt']} checks; "
                               "check the forger.")
    else:
        st["unatt"] = 0
    if prev is None:  # first look after start: remember, do not report
        return events, probs
    if cur.get("registered") and not prev.get("registered"):
        events.append(("ok", "Validator registered", f"'{cur.get('name')}' at height {cur.get('height')}."))
    if not cur.get("registered"):
        return events, probs
    if prev.get("registered") and cur.get("status") != prev.get("status") and cur.get("status"):
        bad = cur["status"].lower() in BAD_STATUS
        events.append(("bad" if bad else "info", "Validator status changed",
                       f"{prev.get('status') or '-'} -> {cur['status']}."))
    if cur.get("seated") and not prev.get("seated"):
        events.append(("ok", "Validator seated", f"Rank {cur.get('rank')} in round {cur.get('round')}."))
    elif prev.get("seated") and not cur.get("seated"):
        events.append(("bad", "Validator lost its seat",
                       f"Round {cur.get('round')}, rank {cur.get('rank')}, vote weight {cur.get('weight', 0):,.2f} {UNIT}."))
    elif cur.get("seated") and prev.get("rank") and cur.get("rank") \
            and abs(cur["rank"] - prev["rank"]) >= RANK_STEP:
        events.append(("info", "Validator rank changed", f"{prev['rank']} -> {cur['rank']} (round {cur.get('round')})."))
    return events, probs


def validator_target(cfg, node):
    """(address, name) when this node is the relay picked on the Validator screen and the watch is on."""
    vc = cfg.get("validator") or {}
    if not cfg.get("alerts", {}).get("validator") or vc.get("node") != node_name(node):
        return None
    addr, name = vc.get("address", "").strip(), vc.get("name", "").strip()
    return (addr, name) if (addr or name) else None


# ---------------------------------------------------------------- background watcher

class Watcher(threading.Thread):
    """Checks every watched node on a timer. notify(node, level, title, text); on_status(node, d)."""

    def __init__(self, get_cfg, notify, on_status=None, latest=ops.latest_release, on_validator=None):
        super().__init__(daemon=True)
        self.get_cfg, self.notify, self.on_status, self.latest = get_cfg, notify, on_status, latest
        self.on_validator = on_validator
        self.vstate = {}  # node name -> (time, validator_state) of the last validator check
        self.state = {}
        self.wake = threading.Event()
        self.stop_ev = threading.Event()
        self.last_release_check = 0
        self.release = None
        self.once = False  # check every saved node one time, also with the background checks off

    def stop(self):
        self.stop_ev.set()
        self.wake.set()

    def check_now(self):
        self.wake.set()

    def look_once(self):
        """Read every saved node one time, so that the start screen shows its state. Changes nothing on them."""
        self.once = True
        self.wake.set()

    def run(self):
        while not self.stop_ev.is_set():
            cfg = self.get_cfg()
            al = cfg.get("alerts", {})
            once, self.once = self.once, False
            self.check_all(cfg, once)
            interval = max(1, int(al.get("interval", 5))) * 60
            self.wake.wait(interval)
            self.wake.clear()

    def check_all(self, cfg, once=False):
        """Every watched node (once: every saved node), all at the same time: one slow server delays only itself."""
        al = cfg.get("alerts", {})
        jobs, watched = [], []
        for n in list(cfg.get("nodes", [])):
            if al.get("enabled") and n.get("watch"):
                watched.append(n)
                jobs.append((self.check_node, n, al, validator_target(cfg, n)))
            elif once:
                jobs.append((self.check_node, n, {**al, "auto_drop": False}))
        if al.get("enabled") and al.get("release", True) and time.time() - self.last_release_check > RELEASE_EVERY:
            self.last_release_check = time.time()
            jobs.append((self._look_for_release,))
        threads = [threading.Thread(target=f, args=a, daemon=True) for f, *a in jobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if al.get("release", True):
            for n in watched:
                self._tell_release(node_name(n))

    def _look_for_release(self):
        try:
            self.release = self.latest()
        except Exception:  # noqa: BLE001  offline: try again next time
            self.last_release_check = time.time() - RELEASE_EVERY + 1800

    def _tell_release(self, name):
        st = self.state.get(name, {})
        inst, tag = st.get("installed"), (self.release or {}).get("tag")
        if inst and tag and ops.is_newer(self.release["version"], inst) and st.get("told_release") != tag:
            st["told_release"] = tag
            self.notify(name, "info", "heartwood upgrade available",
                        f"{tag} is out (installed {inst}). Open the relay page > Upgrade.")

    def check_forger(self, n, settings):
        name = node_name(n)
        st = self.state.setdefault(name, {"problems": {}})
        d = None
        try:
            node = ops.Node(n["host"], n["port"], n["user"], n["key"]).connect(timeout=12)
            try:
                d = forger.parse_forger_status(node.run(forger.FORGER_STATUS, timeout=60)[1])
                # first block signed: drop --never-signed right after a signature, well before the next slot
                if settings.get("auto_drop", True) and forger.signing_state(d)[0] == "drop" \
                        and d.get("record_age") is not None and d["record_age"] < 240:
                    rc, _out = node.run(forger.DROP_NEVER_SIGNED, timeout=120)
                    if rc == 0:
                        self.notify(name, "ok", "First block signed",
                                    "Signing record written; the forger now runs without --never-signed.")
                        d = forger.parse_forger_status(node.run(forger.FORGER_STATUS, timeout=60)[1])
            finally:
                node.close()
        except Exception:  # noqa: BLE001
            d = None
        record(n, d)
        new = forger_problems(d, st, settings)
        for level, title, text in changes(st.get("problems", {}), new):
            self.notify(name, level, title, text)
        st["problems"] = new
        st["last"] = d
        if self.on_status:
            self.on_status(name, d, new)
        return new

    def check_node(self, n, settings, vtarget=None):
        if role(n) == "forger":
            return self.check_forger(n, settings)
        name = node_name(n)
        st = self.state.setdefault(name, {"problems": {}})
        d = vlist = None
        try:
            node = ops.Node(n["host"], n["port"], n["user"], n["key"]).connect(timeout=12)
            try:
                d = ops.parse_status(node.run(ops.STATUS, timeout=60)[1])
                if vtarget and d and d.get("api_ok"):
                    vlist = parse_validator_list(node.run(ops.VALIDATOR_LIST, timeout=60)[1])
            finally:
                node.close()
        except ops.UnknownHost:
            d = None
        except Exception:  # noqa: BLE001
            d = None
        record(n, d)
        new = problems(d, st, settings)
        if vtarget:
            if vlist is None:  # no answer this time: keep the last validator problem
                if "forger" in st["problems"]:
                    new["forger"] = st["problems"]["forger"]
            else:
                cur = validator_state(find_validator(vlist, *vtarget))
                prev = st.get("validator")
                events, vprobs = validator_events(prev, cur, st)
                st["validator"] = cur
                new.update(vprobs)
                self.vstate[name] = (time.time(), cur)
                for level, title, text in events:
                    self.notify(name, level, title, text)
                if self.on_validator:
                    self.on_validator(name, cur, len(vlist))
        else:
            st.pop("validator", None)
        for level, title, text in changes(st["problems"], new):
            self.notify(name, level, title, text)
        pay = payout.status(d)
        for text in payout.paid(st.get("payout"), pay):
            self.notify(name, "ok", "Voters paid", text)
        st["payout"] = pay or st.get("payout")
        st["problems"] = new
        st["installed"] = ops.installed_version(d) if d else None
        if self.on_status:
            self.on_status(name, d, new)
        return new
