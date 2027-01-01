"""IceRoot Node Tool - what the tool does with its nodes, without a window: status, restarts, upgrades, key passphrases.

Mixed into App (the Windows tool) and into Core (the Android app). The host class owns the settings and the threads:
cfg, pool, pool_locks, pending, feed, feed_addr, node_last, node_old, node_problems, latest, installed, seats, and the methods log(text,
tag), ui(fn, *args) (run in the window's thread), role(), _saved(fields), _current_node(), _got_status(...),
_show_latest(), _home_events(), _my_address() and _say_result(good, title, text). Methods named _t_* run in a worker thread.
"""
import json
import threading
import time
from pathlib import Path

import node_forger as forger
import node_net as net
import node_ops as ops
import node_rewards as rewards
import node_slots as slots
import node_watch as watch
from node_net import UNIT


def hm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def when(ts):
    """Time today, 'Yesterday', or the day."""
    days = (time.mktime(time.localtime()[:3] + (12, 0, 0, 0, 0, -1))
            - time.mktime(time.localtime(ts)[:3] + (12, 0, 0, 0, 0, -1))) / 86400
    return hm(ts) if days < .5 else "Yesterday" if days < 1.5 else time.strftime("%d.%m.", time.localtime(ts))


class Flows:
    # ------------------------------------------------------------ connections
    def _drop(self, fields):
        n = self.pool.pop(fields, None)
        if n:
            n.close()

    def _ensure_node(self, fields):
        host, port, user = fields
        with self.pool_locks.setdefault(fields, threading.Lock()):
            n = self.pool.get(fields)
            if not (n and n.alive()):
                net.need((self._saved(fields) or {}).get("network"))
                key = (self._saved(fields) or {}).get("key") or self.cfg["key"]
                if not Path(key).exists():
                    raise RuntimeError("No SSH key yet. Use Set up key login first.")
                self._drop(fields)
                n = self.pool[fields] = ops.Node(host, port, user, key).connect()
                self.log(f">> Connected to {user}@{host}:{port} with key", "ok")
            return n

    def _ask_node(self, fields, script):
        """Answer of a short script. An open connection can be dead without knowing it (the PC slept): once more then."""
        old = self.pool.get(fields)
        n = self._ensure_node(fields)
        try:
            return n.run(script, timeout=12 if n is old else 40)[1]
        except Exception:  # noqa: BLE001
            self._drop(fields)
            if n is not old:
                raise
        return self._ensure_node(fields).run(script, timeout=40)[1]

    @staticmethod
    def _where(n):
        return n["host"], int(n["port"]), n["user"]

    # ------------------------------------------------------------ nodes that belong together
    def _relay_of(self, n):
        rel = next((x for x in self.cfg["nodes"] if watch.node_name(x) == n.get("relay")), None)
        if not rel:
            raise RuntimeError("This forger has no saved relay. Set the relay up (or save it) first.")
        return rel

    def _linked(self):
        """(relay, its forgers) for the open node; (None, []) when it is not part of such a pair. Compared by the
        relay's address, so a server that is saved twice still finds its forger."""
        n = self._current_node()
        try:
            rn = self._relay_of(n) if n and watch.role(n) == "forger" else n
        except RuntimeError:
            rn = None
        fns = []
        for x in self.cfg["nodes"] if rn else ():
            if watch.role(x) == "forger":
                try:
                    if self._relay_of(x)["host"] == rn["host"]:
                        fns.append(x)
                except RuntimeError:
                    pass
        return (self._relay_of(fns[0]), fns) if fns else (None, [])

    def _linked_forger(self):
        return next(iter(self._linked()[1]), None)

    # ------------------------------------------------------------ your validators
    def _more(self):
        """Validators you track besides those of your forgers."""
        return (self.cfg.get("validator") or {}).get("more") or []

    def _own(self):
        """Addresses of all your validators: of the forgers, of the validator page, and the tracked ones."""
        found = [n.get("address") for n in self.cfg["nodes"] if watch.role(n) == "forger"]
        found += [(self.cfg.get("validator") or {}).get("address"), *self._more()]
        return list(dict.fromkeys(a for a in found if a and forger.ADDR_RE.fullmatch(a)))

    own_seen = ()

    def _look_own(self):
        """Once a second: read the figures of a new validator at once. A forger's address arrives with its first status."""
        own = self._own()
        if own != self.own_seen:
            self.own_seen = own
            self.seats.wake.set()

    def _track(self, who):
        """Track one more validator, by name or address. ValueError says why not."""
        who, all_ = who.strip().lower(), self.seats.snap.get("all")
        if not all_:
            raise ValueError("The list of validators is not here yet. Try again in a moment.")
        address = next((a for a, x in all_.items() if who in (a, (x.get("name") or "").lower())), None)
        if not address:
            raise ValueError("No validator on the testnet has this name or address.")
        if address in self._own():
            raise ValueError("This validator is on the start screen already.")
        self.cfg.setdefault("validator", {})["more"] = [*self._more(), address]
        ops.save_config(self.cfg)
        self.seats.wake.set()

    def _untrack(self, address):
        self.cfg["validator"]["more"] = [a for a in self._more() if a != address]
        ops.save_config(self.cfg)

    def _next_view(self, v):
        """(slot view, name) of whichever of your validators comes next, with the places of all of them as "mines".
        The name is empty with only one. v: the view to use when none has a slot in this round."""
        snap, now, own = self.feed.snap, time.time(), self._own()
        views = [(a, w) for a in own if (w := slots.view({**snap, "address": a}, now)) and w["mine"]]
        if not views:
            return v, ""
        rank = {"now": 0, "before": 1, "after": 2}
        who, first = min(views, key=lambda x: (rank[x[1]["state"]], x[1]["due"] if x[1]["state"] == "before" else -x[1]["due"]))
        name = (self.seats.snap.get("all") or {}).get(who, {}).get("name") if len(own) > 1 else ""
        return {**first, "mines": [w["mine"] for _a, w in views]}, name or ""

    # ------------------------------------------------------------ status
    def _t_status(self, fields, role=None):
        """Read the node's status and show it. Returns it. role: for a node that is not saved yet."""
        n = self._saved(fields)
        role = watch.role(n) if n else role or self.role()
        d = (forger.parse_forger_status(self._ask_node(fields, forger.FORGER_STATUS)) if role == "forger" else
             ops.parse_status(self._ask_node(fields, ops.STATUS)))
        host, port, user = fields
        try:
            watch.record({"host": host, "port": port, "user": user}, d)
        except OSError:
            pass
        self.ui(self._got_status, fields, role, d)
        if role == "forger":
            st, text = forger.signing_state(d)
            self.log(f"   forger {d.get('active') or 'unknown'} | relay link {d.get('link') or '?'} | "
                     f"{d.get('records')} signing record(s){' | --never-signed on' if d.get('never_signed') == 'yes' else ''}")
            self.log(("   " if st in ("ok", "first") else "!! ") + text, None if st in ("ok", "first") else "warn")
            if d.get("refuse"):
                self.log("!! last refusal in the log: " + d["refuse"], "bad")
        else:
            self.log(self._status_text(d))
        return d

    def _status_text(self, d):
        bits = [f"relay {d.get('active') or 'unknown'}"]
        if d.get("api_ok"):
            bits.append(f"height {d.get('height')} {'synced' if d.get('synced') else 'syncing'}")
            if d.get("genesis_ok") is False or d.get("chain_ok") is False:
                bits.append("WRONG CHAIN")
        else:
            bits.append("starting, API not open yet" if d.get("starting") else "API not answering")
        if d.get("peers"):
            bits.append(d["peers"] + " responsive")
        return "   " + " | ".join(bits)

    def _t_script(self, fields, script, label=None):
        n = self._ensure_node(fields)
        rc, _ = n.run(script, on_line=self.log)
        self.log(f">> finished (exit {rc})", "ok" if rc == 0 else "bad")
        return rc

    def _load_last(self):
        try:
            old = json.loads((ops.app_dir() / "last.json").read_text("utf-8"))
            return {k: v for k, v in old.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _keep(self, n, d):
        """Remember a node's answer (None: not reachable) for the start screen."""
        name = watch.node_name(n)
        self.node_last[name] = (time.time(), d)
        if not d:
            return
        self.node_old[name] = {k: v for k, v in d.items() if k not in ("api", "lastlog", "refuse")}
        try:
            (ops.app_dir() / "last.json").write_text(json.dumps(self.node_old), "utf-8")
        except (OSError, TypeError):
            pass
        addr = d.get("validator")
        if watch.role(n) == "forger" and addr and n.get("address") != addr:
            n["address"] = addr
            ops.save_config(self.cfg)

    def _slot_words(self, v):
        """(big text before the number, number, color, line under it)"""
        if v is None:
            err = self.feed.snap.get("error")
            return ("Slot times not available", "", "ink", "The public testnet API does not answer.") if err else \
                ("Reading the round...", "", "ink", "")
        rnd = f"Round {v['round']:,}, slot {v['pos']} of {v['seats']}"
        if not self.feed_addr:
            return rnd, "", "ink", "Add your forger to see your own slot here."
        st = v["state"]
        if st == "before":
            return "Your slot in", slots.clock_text(v["left"]), "slot", f"{rnd}. Yours is {v['mine']}, due at {hm(v['due'])}:{time.strftime('%S', time.localtime(v['due']))}."
        if st == "now":
            return "Your slot is", "now", "slot", rnd + "."
        if st == "after":
            left = f"The next round starts in {slots.clock_text(v['round_left'])}."
            if v["block"]:
                return "Your block is made", "", "ink", f"Block {v['block']:,}. {left}"
            if v["missed"]:
                return "You missed your slot", "", "miss", f"Slot {v['mine']} of round {v['round']:,} has no block. {left}"
            return "Your slot is over", "", "ink", "Its block is not on the chain yet."
        if st == "noseat":
            return "No slot this round", "", "ink", f"{rnd}. Your validator is not among the {v['seats']} seats."
        return "New round", "", "ink", rnd + ". Reading the new order..."

    def _node_state(self, n):
        """(word, color, problem text) for a saved node."""
        name = watch.node_name(n)
        pr = self.node_problems.get(name)
        ts, d = self.node_last.get(name, (None, None))
        if pr:
            k = next(iter(pr))
            return watch.TITLES.get(k, "Problem"), "brick", pr[k]
        if ts is None:
            return "Checking..." if name in self.node_old else "Not checked yet", "mute", ""
        if d is None:
            return "Not reachable", "brick", "The last connection failed."
        if d.get("active") != "active":
            return "Stopped", "brick", ""
        if d.get("starting"):
            return "Starting", "warn", ""
        if watch.role(n) == "relay":
            return ("Synced", "ok", "") if d.get("synced") else ("Syncing", "warn", "")
        st = forger.signing_state(d)[0]
        if st == "first":
            return "Waiting for its first block", "warn", ""
        if st == "missing":
            return "No signing record", "brick", forger.signing_state(d)[1]
        return "Running", "ok", ""

    def _wait_words(self, v, needs):
        if v is None:
            return "The slot times are not available right now."
        if slots.after_slot_works(v, needs):
            left = (v["seats"] - v["mine"]) * 8
            return f"After your block at {hm(v['due'])} you have at least {slots.clock_text(left)} before your next slot can come."
        if v["state"] == "after" and v["block"] is None and not v["missed"]:
            return "Your block is not on the chain yet."
        if v["state"] in ("before", "now"):
            return "Your slot is late in this round, and the order of the next round is not known yet."
        return f"The next round starts in {slots.clock_text(v['round_left'])}, and its order is not known yet."

    def _relay_words(self, d):
        """(headline, color) of a relay's status."""
        act = d.get("active") or "unknown"
        gap = (watch._num(d.get("netheight")) or 0) - (d.get("height") or 0)
        if act != "active":
            return f"Relay service: {act}", "brick"
        if d.get("starting"):
            return "The relay is starting...", "warn"
        if not d.get("api_ok"):
            return "The relay runs but its API does not answer", "brick"
        if d.get("genesis_ok") is False or d.get("chain_ok") is False:
            return "Wrong chain: check genesis and chain ID", "brick"
        if d.get("stage") == "upgrade_required":
            return "Stopped at a network upgrade: upgrade heartwood", "brick"
        if d.get("synced"):
            return "Synced, level with the network", "ok"
        return "Syncing" + (f", {gap:,} blocks to go" if gap > 0 else ""), "warn"

    CHECKS = {"relay": ("Relay is synced", "Relay is not synced"), "link": ("Relay link is up", "Relay link is down"),
              "forger": ("Forger is running", "Forger is not running"),
              "record": ("Signing record is written", "Forger refuses to sign"),
              "seat": ("Validator has a seat", "Validator has no seat")}

    def _sign_checks(self, d, n):
        """Lines of 'Can it sign?' for a forger's status: key -> (True, False, "wait" or None, text, None, "fix" or "drop")."""
        lk, out = d.get("link"), {}
        out["link"] = None if not lk else lk == "up", (d.get("relays") or "").strip("[]").replace('"', ""), None
        act = d.get("active") or "unknown"
        since = (d.get("since") or "").split()
        text = (f"since {since[1][8:]}.{since[1][5:7]}. {since[2][:5]}" if len(since) >= 3 else act) + \
            (f", {d['restarts']} restarts" if d.get("restarts") not in (None, "", "0") else "")
        if act != "active":
            text = act
        elif d.get("ntp") and d["ntp"] != "yes":
            text += ", clock not synchronized"
        out["forger"] = act == "active", text, None
        st, _why = forger.signing_state(d)
        age = d.get("record_age")
        ago = "" if age is None else f"{age // 60} min ago" if age < 7200 else f"{age // 3600} hours ago"
        if d.get("refuse") and st == "ok":
            out["record"] = False, "last refusal: " + d["refuse"][:60], None
        else:
            out["record"] = ({"ok": True, "first": "wait", "drop": "wait", "missing": False}[st],
                             {"ok": ago, "first": "waiting for the first block", "drop": "written; --never-signed is still on",
                              "missing": "no signing record"}[st], {"missing": "fix", "drop": "drop"}.get(st))
        rel = next((x for x in self.cfg["nodes"] if watch.node_name(x) == (n or {}).get("relay")), None)
        rd = self.node_last.get(watch.node_name(rel), (0, None))[1] if rel else None
        if rd:
            h = rd.get("height")
            out["relay"] = bool(rd.get("synced")), f"height {h:,}" if isinstance(h, int) else "API not answering", None
        else:
            out["relay"] = None, "not checked yet" if rel else "no saved relay", None
        return out

    def _seat_check(self, v):
        if v is None or v["state"] == "wait" or not self.feed_addr:
            return None, "no validator address yet" if not self.feed_addr else "reading the round"
        if v["state"] == "noseat":
            return False, "not among the seats of this round"
        rk = self.feed.snap.get("ranks", {}).get(self.feed_addr)
        return True, f"rank {rk} of {v['seats']}" if rk else ""

    def _guard_words(self, role, v, n):
        """(title, text, button to wait for a safe moment or None): may the open node n be restarted now?"""
        p = self.pending
        if role != "forger" and not (n and self._linked_forger()):
            return "No forger uses this relay.", "You can restart it at any time. It is offline for a few seconds.", None
        if p and n and p["node"] == watch.node_name(n):
            return (f"{p['label']} is waiting for a safe moment.",
                    f"It starts by itself while the tool is open. {self._wait_words(v, p['needs'])}", "Cancel")
        if v is None:
            if self.feed.snap.get("error"):
                return ("Slot times are not available.", "The public testnet API does not answer. A good moment for a "
                        "restart is right after one of your blocks.", None)
            return "Reading the round...", "One moment, then you see whether a restart is safe.", None
        if v["state"] == "noseat":
            return "Safe to restart.", ("Your validator has no slot this round." if self.feed_addr else
                                        "The tool does not know your validator address yet. Open the forger once."), None
        if slots.safe(v, slots.RESTART_NEEDS):
            return "Safe to restart.", (f"Your slot comes in {slots.clock_text(v['free'])}." if v["state"] == "before" else
                                        f"Your slot can come again in {slots.clock_text(v['free'])} at the earliest."), None
        return ("A restart now could miss your slot.", self._wait_words(v, slots.RESTART_NEEDS),
                "Restart after my slot" if slots.after_slot_works(v, slots.RESTART_NEEDS) else "Restart when it is safe")

    # ------------------------------------------------------------ figures: key -> (value, line under it, color, its color)
    def _relay_facts(self, d):
        h, nh = d.get("height"), watch._num(d.get("netheight"))
        gap = nh - h if isinstance(h, int) and nh else None
        wrong = d.get("genesis_ok") is False or d.get("chain_ok") is False
        ok, total = watch.peers_split(d.get("peers"))
        return {"height": (f"{h:,}" if isinstance(h, int) else "-",
                           "" if h is None else "wrong chain" if wrong else f"{gap} behind the network" if gap and gap > 3
                           else "level with the network" if d.get("synced") else "syncing", "ink", "brick" if wrong else "mute"),
                "peers": (f"{ok} of {total}" if total != "" else "-",
                          "responsive" if total != "" else "no recent peer check" if d else "", "ink", "mute"),
                "disk": self._disk_fact(d)}

    def _disk_fact(self, d):
        disk, boot = watch._num(d.get("disk")), d.get("reboot") == "yes"
        return (f"{disk}%" if disk is not None else "-", "reboot needed" if boot else "RAM " + d["mem"] if d.get("mem") else "",
                "warn" if (disk or 0) >= 85 else "ink", "warn" if boot else "mute")

    def _forger_facts(self, d, n):
        s = self.feed.snap
        mine = s.get("address") and s.get("address") == n.get("address")
        own, out = s.get("own") if mine else None, {}
        if own:
            at = when(own[0][0])
            out["block"] = f"{own[0][2]:,}", f"made {at}" if at != hm(own[0][0]) else f"made at {at}", "ink", "mute"
        else:
            out["block"] = "-", f"{d['forged']} in the log in 24 hours" if d.get("forged") else "none yet" if d else "", "ink", "mute"
        missed = [t for t in s.get("missed", []) if t > time.time() - 86400] if mine and s.get("missed") is not None else None
        out["missed"] = ("-" if missed is None else str(len(missed)), "last 24 hours" if missed is not None else "",
                         "miss" if missed else "ink", "mute")
        sums = s.get("earned") if mine else None
        out["earned"] = (rewards.text(sums["today"]) if sums else "-", f"{rewards.text(sums['total'])} in all" if sums else "",
                         "ink", "mute")
        lk = d.get("link")
        out["link"] = (lk.capitalize() if lk else "-", "private, WireGuard" if n.get("link", "wireguard") == "wireguard"
                       else "public address", "brick" if lk == "down" else "ink", "mute")
        return out

    def _earned_facts(self):
        """Payouts of the open forger. Exact, or marked Est. while older blocks are still being read."""
        s = self.feed.snap
        ok = s.get("address") and s.get("address") == self._my_address()
        sums, out = s.get("earned") if ok else None, {}
        for k in ("today", "week", "total"):
            n = sums[k][1] if sums else 0
            out[k] = (rewards.text(sums[k]) if sums else "-", f"{UNIT} for {n:,} block{'' if n == 1 else 's'}" if sums else
                      "reading the blocks..." if ok and k == "today" else "", "ink", "mute")
        rank = s.get("ranks", {}).get(s["address"]) if ok else None
        day = rewards.per_day(*s.get("reward") or (None, 0), rank, s.get("filled")) if ok else None
        out["day"] = "-" if day is None else rewards.text((day, 0, False)), "" if day is None else f"{UNIT} at rank {rank}", "ink", "mute"
        return out

    def _called(self, name, _title):
        """How an event names its node."""
        return f"  ({name})"

    def _happened(self, count=6):
        """The newest alerts, actions, blocks and missed slots: ((when, text, color), ...)."""
        s = self.feed.snap if getattr(self, "feed", None) else {}
        ev = [(e["ts"], e["title"] + (f": {e['text']}" if e["text"] else "") + self._called(e["node"], e["title"]),
               {"bad": "brick", "ok": "ink"}.get(e["level"], "ink")) for e in watch.last_events(count + 2)]
        if s.get("own"):
            t, _r, h = s["own"][0]
            ev.append((t, f"Forger made block {h:,}", "ink"))
        for _a, _b, ms in slots.by_day(s.get("missed") or [], time.time()):
            if ms:
                ev.append((ms[-1], f"{len(ms)} slot{'s' if len(ms) > 1 else ''} missed" +
                           (f" between {hm(ms[0])} and {hm(ms[-1])}" if len(ms) > 1 else f" at {hm(ms[0])}"), "miss"))
        return tuple((when(t), x, c) for t, x, c in sorted(ev, reverse=True)[:count])

    # ------------------------------------------------------------ restarts
    def _t_restart(self, fields, script, role):
        t0 = time.time()
        rc = self._t_script(fields, script)
        name = f"{fields[2]}@{fields[0]}"
        n = next((x for x in self.cfg["nodes"] if (x["host"], int(x["port"]), x["user"]) == fields), None)
        self._event(watch.node_name(n) if n else name, "ok" if rc == 0 else "bad",
                    f"{role.capitalize()} restarted" if rc == 0 else f"{role.capitalize()} restart failed")
        if rc == 0 and role == "relay":
            self._t_until_synced(fields, t0)
        self._t_status(fields)
        return rc

    def _t_until_synced(self, fields, t0, limit=90, every=3):
        """After a relay restart: wait until its API answers and it is synced, so that a start does not look like a fault."""
        self.log("   waiting until the relay answers and is synced...")
        while time.time() - t0 < limit:
            d = ops.parse_status(self._ask_node(fields, ops.STATUS))
            if d.get("active") != "active":
                return
            if d.get("synced"):
                self.log(f">> Relay synced again {time.time() - t0:.0f} seconds after the restart began", "ok")
                return
            self.ui(self._got_status, fields, "relay", d)
            time.sleep(every)
        self.log(f"!! The relay is not synced {limit} seconds after the restart. It may need more time: press Refresh.", "warn")

    def _event(self, node, level, title, text=""):
        try:
            watch.add_event(node, level, title, text)
        except OSError:
            pass
        self.ui(self._home_events)

    # ------------------------------------------------------------ upgrades
    def _can_upgrade(self):
        """This node, or one linked to it (they are upgraded together), runs an older release than the newest."""
        if not self.latest:
            return False
        rn, fns = self._linked()
        known = [self.installed] + [ops.installed_version(self.node_last.get(watch.node_name(n), (0, None))[1])
                                    for n in ([rn, *fns] if fns else [])]
        return any(v and ops.is_newer(self.latest["version"], v) for v in known)

    def _t_check_upgrade(self, fields):
        have = self.installed or ops.installed_version(self._t_status(fields))
        rel = ops.latest_release()
        self.latest = rel
        if not rel:
            self.log("!! No testnet release with a Linux build found on GitHub.", "bad")
        else:
            rn, fns = self._linked()
            for n in [rn, *fns] if fns else []:     # the other nodes of the pair are upgraded with this one
                if self._where(n) == fields:
                    continue
                name = watch.node_name(n)
                try:
                    v = ops.installed_version(self._t_status(self._where(n)))
                    self.log(f">> {name}: {v or 'unknown'}", "me")
                    if v and (not have or ops.is_newer(have, v)):
                        have = v
                except Exception as e:  # noqa: BLE001
                    self.log(f"!! {name}: {e}", "warn")
            newer = have and ops.is_newer(rel["version"], have)
            self.log(f">> Installed{" (oldest)" if fns else ""}: {have or 'unknown'}   Latest: {rel['tag']} "
                     f"({rel['published']})", "me")
            self.log(">> Upgrade available. Read the release notes, then press Upgrade." if newer
                     else ">> You are on the latest release.", "warn" if newer else "ok")
        self.ui(self._show_latest)

    def _t_pair_upgrade(self, rn, fns, tag, backup=False):
        self._t_reported([rn, *fns], tag, lambda: self._pair_steps(rn, fns, tag, backup))

    def _t_reported(self, nodes, tag, steps):
        """Run the steps of an upgrade, then read every node again and say plainly what came out of it.
        steps() returns None, or a sentence that says what went wrong."""
        before = {}
        for n in nodes:
            before[watch.node_name(n)] = ops.installed_version(self._t_status(self._where(n)))
        try:
            why = steps()
        except Exception as e:  # noqa: BLE001 - a lost connection, for example: the nodes are read again below
            why = str(e) or e.__class__.__name__
        want, good, lines = ops.parse_version(tag), True, []
        for n in nodes:
            name, role = watch.node_name(n), watch.role(n)
            try:
                d = self._t_status(self._where(n))
            except Exception as e:  # noqa: BLE001
                d = {}
                self.log(f"!! {name}: {e}", "bad")
            ok, text = ops.upgrade_result(d, before[name], want)
            good = good and ok
            lines.append(f"{role.capitalize()} {name}: {text}")
            self._event(name, "ok" if ok else "bad", f"{role.capitalize()}: {text}")
        good = good and not why
        title = f"Upgrade to {tag} successful" if good else f"Upgrade to {tag} did not finish"
        if why:
            lines += ["", why, "The output on this page has the details."]
        self.log(f"\n>> {title}", "ok" if good else "bad")
        for ln in lines:
            self.log("   " + ln, "ok" if good else "warn")
        self.ui(lambda: self._say_result(good, title, "\n".join(lines)))

    def _pair_steps(self, rn, fns, tag, backup):
        """The documented order. Returns None, or what went wrong."""
        for n in [rn, *fns]:
            if self._ensure_node(self._where(n)).run(ops.PASS_CHECK, on_line=self.log)[0] != 0:
                return f"The passphrase file of {watch.node_name(n)} is missing. Nothing was changed."
        self.log(">> 1/5 Stopping the forger", "me")
        for n in fns:
            self._ensure_node(self._where(n)).run(forger.FORGER_STOP, on_line=self.log)
        self.log(f">> 2/5 Updating the relay {rn['host']}", "me")
        if ops.run_detached(self._ensure_node(self._where(rn)), ops.upgrade_script(tag, backup), on_line=self.log) != 0:
            if not self._relay_synced(rn, 30):
                return ("The relay's upgrade failed and the relay is not synced. The forger stays stopped: fix the relay, "
                        "then press Start on the forger's page.")
            self.log(">> The relay runs, so the forger is started again", "me")
            for n in fns:
                self._ensure_node(self._where(n)).run(forger.FORGER_START, on_line=self.log)
            return "The relay's upgrade failed. The relay is running, and the forger was started again without an upgrade."
        self.log(">> 3/5 Waiting for the relay to sync", "me")
        if not self._relay_synced(rn, 180):
            return ("The relay was upgraded but is not synced yet, so the forger stays stopped. Once the relay is synced, "
                    "press Upgrade again.")
        failed = [watch.node_name(n) for n in fns if not self._t_forger_upgrade(n, tag)]
        return f"The forger {', '.join(failed)} was not upgraded or did not start." if failed else None

    def _relay_synced(self, rn, tries, pause=10):
        for i in range(tries):
            d = ops.parse_status(self._ensure_node(self._where(rn)).run(ops.STATUS)[1])
            if d.get("synced"):
                self.log(f"   relay synced at height {d.get('height')}", "ok")
                return True
            if d.get("active") == "failed":
                return False
            if i < tries - 1:
                time.sleep(pause)
        return False

    def _t_forger_upgrade(self, n, tag):
        node = self._ensure_node(self._where(n))
        self.log(f">> 4/5 Updating the forger {n['host']}", "me")
        done, _ = node.run(ops.BUILTIN_ASIDE + f"heartwood update --network testnet --to {tag} --yes --no-restart"
                           " || { RC=$?; restore_aside; exit $RC; }", on_line=self.log)
        if done != 0:
            self.log("!! The forger update failed; it is started again on the release it had.", "bad")
        self.log(">> 5/5 Starting the forger", "me")
        started, _ = node.run(forger.FORGER_START, on_line=self.log)
        return done == 0 and started == 0

    # ------------------------------------------------------------ reports and passphrases
    def _t_install_health(self, fields):
        n = self._ensure_node(fields)
        home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
        n.put_text(f"{home}/heartwood-health.sh", ops.health_script_text())
        n.run("grep -q 'alias health=' ~/.bashrc || "
              "echo \"alias health='~/heartwood-health.sh'\" >> ~/.bashrc", env_pre=False)
        self.log(">> Health check installed as ~/heartwood-health.sh (type 'health' in the terminal)", "ok")
        self._t_script(fields, ops.HEALTH)

    def _t_blocks(self, fields, rn, addr):
        n = self._ensure_node(fields)
        ev = forger.parse_block_events(n.run(forger.block_events_script(7))[1])
        heights = sorted({e["height"] for e in ev if e["kind"] == "forged"})[-60:]
        onchain, rnd = {}, None
        if rn:
            try:
                rnode = ops.Node(rn["host"], rn["port"], rn["user"], rn.get("key") or self.cfg["key"]).connect()
                try:
                    if heights:
                        for ln in rnode.run(forger.block_hashes_script(heights), timeout=120)[1].splitlines():
                            parts = ln.split(" ", 1)
                            if len(parts) == 2 and parts[0].isdigit():
                                onchain[int(parts[0])] = parts[1].strip()
                    out = rnode.run(forger.ROUND_SCRIPT)[1].strip().splitlines()
                    try:
                        rnd = json.loads(out[-1]) if out else None
                    except ValueError:
                        rnd = None
                finally:
                    rnode.close()
            except Exception as e:  # noqa: BLE001
                self.log(f"!! Could not ask the relay: {e}", "warn")
        else:
            self.log("   No saved relay: forged blocks are not checked against the chain.", "warn")
        if not ev:
            self.log("   No forging events in the forger log for 7 days (a validator forges only when seated).")
        for ln in forger.blocks_report(ev, onchain, rnd, addr):
            self.log(ln, "bad" if "NOT on chain" in ln else None)
        self.log("   Missed slots while the forger was down leave no log line; the round line shows "
                 "whether you have a slot now.", "dim")

    def _t_key_passphrase(self, fields, fn, rn, new):
        cur = self._current_node()
        for role, prof in (("forger", fn), ("relay", rn)):
            if not prof:
                continue
            self.log(f">> {role.capitalize()} {prof['host']}", "me")
            same = cur is not None and watch.node_name(cur) == watch.node_name(prof)
            node = self._ensure_node(fields) if same else \
                ops.Node(prof["host"], prof["port"], prof["user"], prof.get("key") or self.cfg["key"]).connect()
            try:
                rc, _ = node.run(forger.key_passphrase_script(role, new), on_line=self.log)
            finally:
                if not same:
                    node.close()
            if rc != 0:
                self.log(f"!! Stopped on the {role}; nothing was changed after this point.", "bad")
                return
        self.log(">> Key passphrase changed. Save the new passphrase in your password manager.", "ok")
