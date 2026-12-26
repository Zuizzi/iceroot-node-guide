"""IceRoot Node Tool for Android - everything behind the screens.

The page (assets/ui/app.js) asks for state() about once a second and calls the methods named api_* when a button is
pressed. What the tool does on the servers is the Windows tool's own code (node_*.py from tool/).

An api_* method returns None or a dict. {"confirm": {...}} makes the page ask first and then call another method,
{"error": text} shows a message, {"save": {...}} hands a file to Android's save dialog, {"open": url} opens a page.
"""
import base64
import json
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

import node_draft as draft
import node_forger as forger
import node_ops as ops
import node_setup as setup
import node_slots as slots
import node_sync as sync
import node_update as upd
import node_rewards as rewards
import node_seats as seats
import node_validator as valid
import node_watch as watch
from node_flows import Flows, hm

LOG_LINES = 3000
UPDATE_EVERY = 6 * 3600
RESUME_TEXT = "Open it again with everything you filled in, and continue from that step?"


class Stop(Exception):
    """A message for the user instead of the action."""


def _tag(text):
    """Color of an output line, as in the Windows tool."""
    low = text.lower()
    return ("ok" if "[ ok ]" in low or text.startswith(">> ") and "done" in low or text.startswith("OK ") or "setup complete" in low else
            "bad" if text.startswith(("!!", "FAIL")) or "[fail]" in low or " error" in low else
            "warn" if "[warn]" in low or text.startswith("WARN") else "me" if text.lstrip().startswith(">> ") else "")


class Output:
    """Lines of one output pane. The page asks for what is new since the number it has."""

    def __init__(self):
        self.lines, self.first, self.lock = [], 0, threading.Lock()

    def add(self, text, tag=None):
        text = re.sub(r"\x1b\[[0-9;]*m", "", str(text))
        with self.lock:
            for ln in text.split("\n"):
                self.lines.append([ln, _tag(ln) if tag is None else tag])
            extra = len(self.lines) - LOG_LINES
            if extra > 0:
                del self.lines[:extra]
                self.first += extra

    def clear(self):
        with self.lock:
            self.first += len(self.lines) + 1    # a gap, so that the page starts over
            self.lines = []

    def since(self, n):
        with self.lock:
            end = self.first + len(self.lines)
            fresh = n < self.first or n > end
            return {"reset": fresh, "next": end, "lines": self.lines[0 if fresh else n - self.first:]}


class Core(Flows):
    """host (MainActivity's side): seal(text), unseal(text), notify(level, title, text), work(label or None, seconds),
    watch(on, minutes, text), version()."""

    def __init__(self, folder, host):
        os.environ["APPDATA"] = str(folder)
        self.host = host
        self.version = str(host.version())
        # When the key store refuses, the draft is kept without its secrets (OSError is what node_draft expects)
        draft.seal = lambda secrets: str(self._key_store(host.seal, json.dumps(secrets)))
        draft.unseal = lambda text: json.loads(str(self._key_store(host.unseal, text)))
        self.cfg = watch.migrate(ops.load_config())
        self.cfg.setdefault("theme", "system")
        self.cfg.setdefault("countdown", False)
        va = self.cfg.setdefault("validator", {})
        va.setdefault("checks", {})
        for n in self.cfg["nodes"]:
            n.setdefault("key", self.cfg["key"])
        ops.save_config(self.cfg)
        self.pool, self.pool_locks = {}, {}
        self.open_name = ""
        self.busy = ""             # label of the running task
        self.reading = set()
        self.pending = None
        self.latest = None
        self.tool_rel = None
        self.update_text = ""
        self.logs = None           # (node name, stop event)
        self.asks = {}
        self.ask_no = 0
        self.effects = []
        self.lock = threading.RLock()
        self.out, self.sout, self.vout = Output(), Output(), Output()
        self.node_last, self.node_old, self.node_problems = {}, self._load_last(), {}
        self.v_proof, self.v_line = None, ""
        self.terms = {}
        # setup
        self.engine = self.setup_failed = self.setup_stop = self.pending_draft = None
        self.setup_running, self.setup_role, self.draft_step = False, "relay", 0
        self.setup_note, self.form, self.secrets, self.steps = "", {}, {}, []
        self.visible, self.working, self.checked = False, None, 0
        self.feed_addr, self.own_seen = "", []
        api = seats.one_at_a_time(slots.ask)
        self.feed = slots.Feed(lambda: self.feed_addr, lambda: self._feed_wanted(), ask=api, cache=ops.app_dir() / "slot-days.json",
                               ledger=lambda a: rewards.Ledger(a, api, ops.app_dir() / "rewards.json"))
        self.seats = seats.Seats(self._own, lambda: self.visible, self.feed, ops.app_dir(), api)
        self.watcher = watch.Watcher(lambda: self.cfg, self._notify, self._watch_status, on_validator=self._v_watch_result)
        self.check_lock = threading.Lock()
        self._sync_watch()
        self._offer_resume()

    def start(self):
        self.feed.start()
        self.seats.start()
        threading.Thread(target=self._ticks, daemon=True).start()
        self._thread(self._look_for_updates)

    @staticmethod
    def _thread(fn, *a):
        threading.Thread(target=fn, args=a, daemon=True).start()

    # ------------------------------------------------------------ what node_flows expects
    def log(self, text, tag=None):
        self.out.add(text, tag)

    def ui(self, fn, *a):
        fn(*a)

    def _saved(self, fields):
        return next((n for n in self.cfg["nodes"] if self._where(n) == tuple(fields)), None)

    def _by_name(self, name):
        return next((n for n in self.cfg["nodes"] if watch.node_name(n) == name), None)

    def _current_node(self):
        return self._by_name(self.open_name)

    def role(self):
        return watch.role(self._current_node())

    @property
    def installed(self):
        return ops.installed_version(self.node_last.get(self.open_name, (0, None))[1])

    def _my_address(self):
        n = self._current_node()
        if n and watch.role(n) == "relay":
            n = self._linked_forger()
        n = n or next((x for x in self.cfg["nodes"] if watch.role(x) == "forger"), None)
        # a tracked validator only without any forger: for a forger it would give the wrong moment for a restart
        return (n or {}).get("address") or self.cfg["validator"].get("address") or ("" if n else next(iter(self._more()), ""))

    def _more(self):
        """Validators you track besides those of your forgers."""
        return self.cfg["validator"].get("more") or []

    def _own(self):
        """Addresses of all your validators: of the forgers, of the validator page, and the tracked ones."""
        found = [n.get("address") for n in self.cfg["nodes"] if watch.role(n) == "forger"]
        found += [self.cfg["validator"].get("address"), *self._more()]
        return list(dict.fromkeys(a for a in found if a and forger.ADDR_RE.fullmatch(a)))

    def _got_status(self, fields, role, d):
        n = self._saved(fields)
        if n:
            self._keep(n, d)

    def _show_latest(self):
        pass

    def _home_events(self):
        pass

    def _say_result(self, good, title, text):
        self._tell(title, text)
        if not self.visible:
            self.host.notify("ok" if good else "bad", title, text)

    # ------------------------------------------------------------ questions to the user
    def _tell(self, title, text):
        self._post({"title": title, "text": text, "ok": "OK", "cancel": ""})

    def _post(self, ask):
        with self.lock:
            self.ask_no += 1
            self.asks[self.ask_no] = {"id": self.ask_no, **ask}
            return self.ask_no

    def _ask(self, title, text, ok):
        """Ask from a worker thread and wait for the answer."""
        ev, res = threading.Event(), {}
        no = self._post({"title": title, "text": text, "ok": ok, "cancel": "Cancel",
                         "done": lambda yes: (res.update(yes=yes), ev.set())})
        if not self.visible:
            self.host.notify("info", title, "The tool waits for your answer.")
        ev.wait()
        self.asks.pop(no, None)
        return res["yes"]

    def api_answer(self, id, yes):
        a = self.asks.pop(id, None)
        if a and a.get("done"):
            a["done"](bool(yes))
        elif a and yes and a.get("call"):
            return getattr(self, "api_" + a["call"])(**a.get("args", {}))

    def _ask_trust(self, e):
        return self._ask("New server key", f"First connection to {e.hostname}.\n\nServer key fingerprint:\n{e.key.get_name()}\n"
                     f"{ops.fingerprint(e.key)}\n\nTo be sure it is your VPS, compare it in your provider's web console "
                     "with:\nssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n\nTrust this server and continue?", "Trust")

    def _trust(self, e):
        if self._ask_trust(e):
            ops.trust_host(e.hostname, e.key)
            return True
        return False

    @staticmethod
    def _confirm(title, text, ok, call, danger=False, fields=(), **args):
        """fields: (key, label, "secret", "text"); their values are added to the arguments of call."""
        return {"confirm": {"title": title, "text": text, "ok": ok, "call": call, "args": args, "danger": danger,
                            "fields": [{"key": k, "label": lab, "kind": kind} for k, lab, kind in fields]}}

    # ------------------------------------------------------------ tasks
    def _task(self, label, fn, *a, out=None):
        """Run fn in a thread. One at a time, as in the Windows tool."""
        with self.lock:
            if self.busy:
                raise Stop(f"{self.busy} is still running.")
            self.busy = label
        say = (out or self.out).add
        say(f"\n== {label}  {time.strftime('%H:%M:%S')}", "dim")
        self._work()

        def run():
            try:
                for _ in range(4):      # an upgrade of a pair can meet more than one new server
                    try:
                        fn(*a)
                        break
                    except ops.UnknownHost as e:
                        if not self._trust(e):
                            say("!! Server key not trusted.", "bad")
                            break
            except Exception as e:  # noqa: BLE001
                msg = str(e) or e.__class__.__name__
                if "Authentication failed" in msg:
                    msg += " Check the user name, or use Server > Set up key login."
                say("!! " + msg, "bad")
            finally:
                self.busy = ""
                self._work()
        self._thread(run)

    def _work(self):
        """Tell Android whether something runs that must go on with the screen off."""
        label = "Setting up a node" if self.setup_running else self.busy or \
            (f"{self.pending['label']} waits for a safe moment" if self.pending else None)
        if label != self.working:
            self.working = label
            self.host.work(label or "")

    def _read_status(self, name):
        """Refresh one node without blocking anything."""
        n = self._by_name(name)
        if not n or self._where(n) in self.reading:
            return
        where = self._where(n)
        self.reading.add(where)
        try:
            self._t_status(where)
            if not self.cfg["alerts"].get("enabled"):   # no later check would clear it
                self.node_problems.pop(name, None)
        except ops.UnknownHost as e:
            self.reading.discard(where)
            if self._trust(e):
                self._read_status(name)
        except Exception as e:  # noqa: BLE001
            self.log(f"!! {name}: {e}", "bad")
            self.node_last[name] = (time.time(), None)
        finally:
            self.reading.discard(where)

    # ------------------------------------------------------------ once a second
    def _ticks(self):
        while True:
            try:
                addr = self._my_address()
                if addr != self.feed_addr:
                    self.feed_addr = addr
                    self.feed.wake.set()
                if self._own() != self.own_seen:    # a forger's address arrives with its first status
                    self.own_seen = self._own()
                    self.seats.wake.set()
                self._run_pending(self._slot_view())
                if self.visible and time.time() - getattr(self, "looked", 0) > UPDATE_EVERY:
                    self._thread(self._look_for_updates)
            except Exception as e:  # noqa: BLE001 - the next second tries again
                self.log(f"!! {e}")
            time.sleep(1)

    def _feed_wanted(self):
        return bool(self.visible or self.pending or self.cfg.get("countdown"))

    def _slot_view(self):
        s = self.feed.snap
        return slots.view(s, time.time()) if s.get("address") == self.feed_addr else None

    def set_visible(self, on):
        self.visible = bool(on)
        if on:
            self.feed.wake.set()
            self.seats.wake.set()
            if time.time() - self.checked > 60:
                self.checked = time.time()
                self._thread(self.background_check, True)

    def ongoing(self):
        """[title, text, due]: the lasting notification. due: time of your slot, or 0."""
        v = self._slot_view() if self.cfg.get("countdown") else None
        due = int(v["due"]) if v and v["state"] == "before" else 0
        bad = [name for name, pr in list(self.node_problems.items()) if pr]
        n = sum(bool(x.get("watch")) for x in self.cfg["nodes"])
        text = (f"{', '.join(bad)}: needs a look." if bad else f"Watching {n} node{'' if n == 1 else 's'}."
                + (f" Checked at {hm(self.checked)}." if self.checked else ""))
        title = "IceRoot Node Tool"
        if v:
            a, _b, _c, _d = self._slot_words(v)
            title = "Your slot comes at " + time.strftime("%H:%M:%S", time.localtime(due)) if due else a
        return json.dumps([title, text, due])

    # ------------------------------------------------------------ background checks
    def background_check(self, once=False):
        """Called by the service's alarm, and once when the app opens. Returns when all nodes have answered."""
        if not self.check_lock.acquire(blocking=False):
            return
        try:
            self.checked = time.time()
            self.watcher.check_all(self.cfg, once)
            if self.watcher.release:
                self.latest = self.watcher.release
        finally:
            self.check_lock.release()

    def _sync_watch(self):
        al = self.cfg["alerts"]
        self.host.watch(bool(al.get("enabled")) or bool(self.cfg.get("countdown")), int(al.get("interval", 5)),
                        bool(al.get("enabled")))

    def _notify(self, node, level, title, text):
        self._event(node, level, title, text)
        self.log(f"{'!!' if level == 'bad' else '>>'} [alert] {title} - {node}{': ' + text if text else ''}",
                 {"bad": "bad", "ok": "ok"}.get(level, "warn"))
        self.host.notify(level, title, f"{node}: {text}" if text else node)

    def _watch_status(self, name, d, problems):
        self.node_problems[name] = problems
        n = self._by_name(name)
        if n:
            self._keep(n, d)

    def _v_watch_result(self, name, cur, count):
        self.v_line = valid.watch_text(cur, count)

    # ------------------------------------------------------------ the page's state
    def call(self, name, args):
        """Entry for the page: returns JSON."""
        try:
            fn = self.state if name == "state" else getattr(self, "api_" + name)
            return json.dumps(fn(**json.loads(args or "{}")) or {})
        except (Stop, setup.SetupError, sync.SyncError, ValueError) as e:
            return json.dumps({"error": str(e)})
        except Exception as e:  # noqa: BLE001
            return json.dumps({"error": f"{e.__class__.__name__}: {e}"})

    def state(self, screen="home", out=0):
        with self.lock:
            effects, self.effects = self.effects, []
        ask = next(iter(list(self.asks.values())), None)
        v = self._slot_view()
        s = {"version": self.version, "busy": self.busy, "theme": self.cfg["theme"], "effects": effects,
             "ask": {k: x for k, x in ask.items() if k not in ("done", "call", "args")} if ask else None,
             "update": self.tool_rel["version"] if self.tool_rel else "", "update_text": self.update_text,
             "setup_running": self.setup_running}
        if screen == "home":
            s.update(**self._home(v))
        elif screen == "node" and self._current_node():
            s.update(slot=self._slot_json(v), node=self._node_page(v), out=self.out.since(out))
        elif screen == "setup":
            s.update(setup=self._setup_page(), out=self.sout.since(out))
        elif screen == "validator":
            s.update(validator=self._validator_page(), out=self.vout.since(out))
        elif screen == "settings":
            s.update(settings=self._settings_page())
        return s

    def _slot_json(self, v):
        return {"words": self._slot_words(v), "view": v and {k: v[k] for k in ("round", "pos", "seats", "mine", "cells",
                                                                               "round_left", "state")}}

    def _last(self, name):
        ts, d = self.node_last.get(name, (None, None))
        return (self.node_old.get(name) if ts is None else d) or {}

    def _home_slot(self, v):
        """The countdown to whichever of your validators comes next, and all their slots in the strip."""
        snap, now, own = self.feed.snap, time.time(), self._own()
        views = [(a, w) for a in own if (w := slots.view({**snap, "address": a}, now)) and w["mine"]]
        if not views:
            return self._slot_json(v)
        rank = {"now": 0, "before": 1, "after": 2}
        who, first = min(views, key=lambda x: (rank[x[1]["state"]], x[1]["due"] if x[1]["state"] == "before" else -x[1]["due"]))
        out = self._slot_json(first)
        if len(own) > 1:
            name = (self.seats.snap.get("all") or {}).get(who, {}).get("name")
            a, b, color, line = out["words"]
            out["words"] = a, b, color, f"{name}: {line}" if name else line
        out["view"]["mines"] = [w["mine"] for _a, w in views]
        return out

    def _home(self, v):
        own, now = self._own(), time.time()
        nodes = sorted(self.cfg["nodes"], key=lambda n: (watch.role(n) != "relay", watch.node_name(n)))
        cards, states = [], [self._node_state(n) for n in nodes]
        for n, (word, color, why) in zip(nodes, states):
            name = watch.node_name(n)
            d, rows = self._last(name), watch.load(n, now - 86400)
            bar = [None] * 48
            for r in rows:      # half hours: False wins, one failed check is worth seeing
                i = min(47, int((r["ts"] - now + 86400) // 1800))
                bar[i] = bool(r["active"]) and bar[i] is not False
            if why:
                note, ncol = why, "brick"
            elif len(rows) > 1:
                sm = watch.summary(rows)
                note, ncol = f"Up in {sm['uptime']:.1f}% of {sm['checks']} checks in the last 24 hours", "mute"
            else:
                note, ncol = "" if self.cfg["alerts"].get("enabled") and n.get("watch") else "Turn on Alerts to record uptime", "mute"
            facts = self._relay_facts(d) if watch.role(n) == "relay" else self._forger_facts(d, n)
            if n.get("address") in own:     # its validator's card has these
                facts = {k: x for k, x in facts.items() if k not in ("missed", "earned")}
            cards.append({"name": name, "role": watch.role(n), "word": word, "color": color, "note": note, "ncolor": ncol,
                          "facts": facts, "bar": bar})
        bad = sum(s[1] == "brick" for s in states)
        text = (f"{bad} of {len(nodes)} nodes need a look." if bad else
                "Checking your nodes..." if any(s[0] in ("Not checked yet", "Checking...") for s in states) else
                "Everything is running." if nodes and all(s[1] == "ok" for s in states) else "")
        return {"slot": self._home_slot(v), "own": [seats.card(a, self.feed.snap, self.seats.snap, now) for a in own],
                "cards": cards, "overall": [text, "brick" if bad else "mute"], "events": self._happened(),
                "alerts": bool(self.cfg["alerts"].get("enabled"))}

    def _node_page(self, v):
        n, name = self._current_node(), self.open_name
        role, d = watch.role(n), self._last(name)
        up = self._can_upgrade()
        ver = ops.installed_version(d) or ""
        p = {"name": name, "role": role, "host": n["host"], "port": n["port"], "user": n["user"], "watch": bool(n.get("watch")),
             "relay": n.get("relay") or "", "guard": self._guard_words(role, v, n), "version": ver, "reading": self._where(n) in self.reading,
             "state": self._node_state(n), "logs": bool(self.logs and self.logs[0] == name), "cards": None,
             "latest": self.latest["tag"] if self.latest else "", "can_upgrade": up,
             "upgrade": f"Upgrade {'both ' if self._linked()[1] else ''}to {self.latest['tag']}" if up else "Check for upgrade",
             "backup_db": bool(self.cfg.get("backup_db")), "auto_drop": bool(self.cfg["alerts"].get("auto_drop", True))}
        if role == "relay":
            text, color = self._relay_words(d) if d else ("Reading the relay...", "mute")
            p.update(head=[text, color], facts=self._relay_facts(d))
            days = watch.disk_forecast(watch.load(n))
            if days is not None and d.get("reboot") != "yes":
                value, _sub, c, sc = p["facts"]["disk"]
                p["facts"]["disk"] = value, f"full in about {days} days" if days < 60 else f"full in about {days // 30} months", c, sc
        else:
            checks = self._sign_checks(d, n) if d else {}
            checks["seat"] = (*self._seat_check(v), None)
            p["checks"] = [[k, self.CHECKS[k][checks.get(k, (None,))[0] is False], *checks.get(k, (None, "", None))]
                           for k in self.CHECKS]
            p.update(earned=self._earned_facts(), days=self._days())
        return p

    def _days(self):
        s = self.feed.snap
        if not (s.get("address") and s.get("address") == self._my_address() and s.get("counts") is not None):
            return {"text": "The history is not available right now." if s.get("history_error") or s.get("error") else
                    "Reading the history..." if self._my_address() else "", "rows": [], "blocks": []}
        now, rows = time.time(), []
        for (a, b, ms), made in zip(slots.by_day(s["missed"], now), s["counts"]):
            rows.append(["Today" if b > now else time.strftime("%a %d", time.localtime(a)), made,
                         [(t - a) / (b - a) for t in ms], (min(now, b) - a) / (b - a)])
        return {"text": f"{len(s['missed'])} missed of {sum(s['counts']) + len(s['missed']):,}", "rows": rows, "blocks": [
            [time.strftime("%H:%M:%S", time.localtime(t)), f"{r:,}", f"{h:,}", "Final" if h <= s.get("final", 0) else "Made"]
            for t, r, h in s["own"][:5]]}

    # ------------------------------------------------------------ tracked validators
    def api_track(self, who=None):
        if who is None:
            return self._confirm("Track a validator", "The validators of your forgers are tracked by themselves. Add another "
                                 "one here to see it on the start screen.", "Track", "track", fields=[("who", "Name or address", "text")])
        who, all_ = who.strip().lower(), self.seats.snap.get("all")
        if not all_:
            raise Stop("The list of validators is not here yet. Try again in a moment.")
        address = next((a for a, x in all_.items() if who in (a, (x.get("name") or "").lower())), None)
        if not address:
            raise Stop("No validator on the testnet has this name or address.")
        if address in self._own():
            raise Stop("This validator is on the start screen already.")
        self.cfg["validator"]["more"] = [*self._more(), address]
        ops.save_config(self.cfg)
        self.seats.wake.set()
        return {"go": "home"}

    def api_untrack(self, address):
        self.cfg["validator"]["more"] = [a for a in self._more() if a != address]
        ops.save_config(self.cfg)

    def api_slotwatch(self):
        """What the Slotwatch screen marks."""
        return {"own": self._own()}

    # ------------------------------------------------------------ nodes
    def api_open(self, name):
        self.open_name = name if self._by_name(name) else ""
        self.cfg["current"] = self.open_name
        self._thread(self._read_status, name)

    def api_refresh(self):
        self._thread(self._read_status, self.open_name)

    def api_refresh_all(self):
        self._thread(self.background_check, True)

    def _node(self):
        n = self._current_node()
        if not n:
            raise Stop("Open a node first.")
        return n

    @staticmethod
    def _address(host, port, user):
        host, user = host.strip(), user.strip()
        try:
            port = int(str(port).strip() or 22)
        except ValueError:
            raise Stop("Port must be a number.") from None
        if not sync.HOST_RE.fullmatch(host) or not sync.USER_RE.fullmatch(user) or not 0 < port < 65536:
            raise Stop("Fill in the VPS address, the port and the username.")
        return host, port, user

    def api_add_node(self, host, port, user, role, relay="", password=""):
        """A node that already runs. With a password the tool's key is installed first."""
        host, port, user = self._address(host, port, user)
        if self._saved((host, port, user)):
            raise Stop("This node is already in the list.")
        if role == "forger" and not self._by_name(relay):
            raise Stop("A forger needs its relay. Add the relay first.")

        def t():
            _path, pub, _new = ops.ensure_key(self.cfg["key"])
            if password:
                ops.install_key_with_password(host, port, user, password, pub)
                self.log(">> Key installed. From now on the tool logs in without a password.", "ok")
            ops.Node(host, port, user, self.cfg["key"]).connect().close()
            extra = {"relay": relay, "link": "wireguard"} if role == "forger" else {}
            n = watch.upsert_node(self.cfg, host, port, user, self.cfg["key"], role=role, **extra)
            ops.save_config(self.cfg)
            self._t_status((host, port, user))
            self.effects.append({"go": "node", "name": watch.node_name(n)})
        self._task("Adding the node", self._with_message(t))

    def _with_message(self, fn):
        """The output pane is not on every screen: say a failure in a window too."""
        def run():
            try:
                fn()
            except ops.UnknownHost:
                raise
            except Exception as e:  # noqa: BLE001
                self._tell("That did not work", str(e) or e.__class__.__name__)
                raise
        return run

    def api_key_login(self, password=None):
        n = self._node()
        if password is None:
            return self._confirm("Set up key login", f"Enter the password of {n['user']} on {n['host']} once. The tool adds "
                                 "its key to the server and does not store the password.", "Add key", "key_login",
                                 fields=[("password", "Password", "secret")])

        def t():
            _path, pub, _new = ops.ensure_key(self.cfg["key"])
            ops.install_key_with_password(n["host"], n["port"], n["user"], password, pub)
            n["key"] = self.cfg["key"]
            ops.save_config(self.cfg)
            self.log(">> Key installed. From now on the tool logs in without a password.", "ok")
            self._t_status(self._where(n))
        self._task("Setting up key login", self._with_message(t))

    def api_remove(self, sure=False):
        n = self._node()
        if not sure:
            return self._confirm("Remove node", f"Remove {self.open_name} from this phone?\n\nNothing changes on the server; "
                                 "its status history is kept.", "Remove", "remove", True, sure=True)
        self._drop(self._where(n))
        self.cfg["nodes"].remove(n)
        self.cfg["current"] = self.open_name = ""
        ops.save_config(self.cfg)
        return {"go": "home"}

    def api_watch_node(self, on):
        self._node()["watch"] = bool(on)
        ops.save_config(self.cfg)

    def api_history(self, days):
        """[[time, blocks behind or None, peers or None, up]] with at most about 300 points."""
        n, span = self._node(), int(days) * 86400
        now = time.time()
        rows, step, out = watch.load(n, now - span), span / 300, []
        for r in rows:
            behind = max(0, r["netheight"] - r["height"]) if r["netheight"] is not None and r["height"] is not None else None
            i = int((r["ts"] - now + span) // step)
            if out and out[-1][4] == i:      # keep the worst of what falls together
                o = out[-1]
                o[1] = max((x for x in (o[1], behind) if x is not None), default=None)
                o[2] = min((x for x in (o[2], r["peers_ok"]) if x is not None), default=None)
                o[3] = o[3] and bool(r["active"])
            else:
                out.append([r["ts"], behind, r["peers_ok"], bool(r["active"]), i])
        sm = watch.summary(rows)
        return {"from": now - span, "to": now, "points": [o[:4] for o in out],
                "uptime": f"{sm['uptime']:.1f}% of {sm['checks']} checks" if sm else ""}

    # ------------------------------------------------------------ restart
    def api_restart(self, sure=False):
        n = self._node()
        role = watch.role(n)
        if not sure:
            linked = role == "forger" or self._linked_forger()
            ok = not linked or slots.safe(self._slot_view(), slots.RESTART_NEEDS)
            return self._confirm(f"Restart {role}", f"Restart the {role} now? It is offline for a few seconds."
                                 + ("" if ok else "\n\nThis could miss your slot. The tool can wait for a safe moment instead: "
                                    "the button beside this one."), "Restart now", "restart", not ok, sure=True)
        self._task(f"Restarting {role}", self._t_restart, self._where(n),
                   forger.FORGER_RESTART if role == "forger" else ops.RESTART, role)

    def api_restart_wait(self):
        n = self._node()
        role = watch.role(n)
        self._wait(n, f"Restart of the {role}", slots.RESTART_NEEDS, lambda: self._task(
            f"Restarting {role}", self._t_restart, self._where(n), forger.FORGER_RESTART if role == "forger" else ops.RESTART, role))

    def _wait(self, n, label, needs, run):
        if self.pending:
            raise Stop(f"{self.pending['label']} is already waiting.")
        self.pending = {"node": watch.node_name(n), "label": label, "needs": needs, "run": run}
        self.log(f">> {label} waits for a safe moment", "me")
        self._work()

    def api_cancel_wait(self):
        if self.pending:
            self.log(f">> {self.pending['label']} is cancelled", "warn")
            self.pending = None
            self._work()

    def _run_pending(self, v):
        p = self.pending
        if not p or self.busy or not slots.safe(v, p["needs"]):
            return
        n = self._by_name(p["node"])
        if n:
            try:    # log in before the moment is used
                self._ensure_node(self._where(n))
            except Exception as e:  # noqa: BLE001
                self.pending = None
                self._work()
                self._event(p["node"], "bad", f"{p['label']} was dropped", str(e))
                self.host.notify("bad", f"{p['label']} was dropped", str(e))
                return
            if not slots.safe(self._slot_view(), p["needs"]) or self.pending is not p:
                return
        self.pending = None
        if n:
            p["run"]()
        self._work()

    # ------------------------------------------------------------ upgrade
    def api_upgrade(self, sure=False, when=""):
        n = self._node()
        if not self._can_upgrade():
            self._task("Checking GitHub", self._t_check_upgrade, self._where(n))
            return None
        rel, (rn, fns), backup = self.latest, self._linked(), bool(self.cfg.get("backup_db"))
        tag = rel["tag"]
        if not sure:
            if fns:
                text = (f"Upgrade these nodes to {tag}, one after the other?\n\nRelay: {watch.node_name(rn)}\n"
                        f"Forger: {', '.join(watch.node_name(x) for x in fns)}\n\nThe forger stops first. The relay is upgraded "
                        "(signature check, " + ("database backup, " if backup else "") + "rollback if it fails) and has to be "
                        "synced again. Then the forger is upgraded and started. A node that is already up to date is left as it is.")
            else:
                text = (f"Upgrade from {self.installed} to {tag}?\n\nThe tool runs heartwood update: it checks the release "
                        "signature, " + ("backs up the database, " if backup else "") + "swaps the binary, waits for the relay's "
                        "sync and rolls back if the relay does not start.")
            text += "\n\nRead the release notes first. The upgrade goes on when the phone's screen is off."
            c = self._confirm(f"Upgrade to {tag}", text, "Upgrade", "upgrade", sure=True, when="now")
            if fns and not slots.safe(self._slot_view(), slots.UPGRADE_NEEDS):
                c["confirm"].update(text=text + "\n\nYour slot could come while the forger is stopped. The tool can wait until "
                                    "at least 4 minutes are free.", ok="Wait, then upgrade",
                                    args={"sure": True, "when": "safe"},
                                    other={"label": "Upgrade now", "args": {"sure": True, "when": "now"}})
            return c
        if fns:
            def run():
                self._task(f"Upgrading relay + forger to {tag}", self._t_pair_upgrade, rn, fns, tag, backup)
        else:
            def steps():
                rc = ops.run_detached(self._ensure_node(self._where(n)), ops.upgrade_script(tag, backup), on_line=self.log)
                return f"The upgrade ended with an error (exit {rc})." if rc else None

            def run():
                self._task(f"Upgrading to {tag}", self._t_reported, [n], tag, steps)
        if when == "safe":
            self._wait(n, "Upgrade of both nodes", slots.UPGRADE_NEEDS, run)
        else:
            run()

    def api_notes(self):
        if not self.latest:
            raise Stop("Press Check for upgrade first.")
        return {"open": self.latest["url"]}

    def api_option(self, key, value):
        if key == "backup_db":
            self.cfg["backup_db"] = bool(value)
        elif key == "auto_drop":
            self.cfg["alerts"]["auto_drop"] = bool(value)
        elif key == "theme" and value in ("system", "light", "dark"):
            self.cfg["theme"] = value
        ops.save_config(self.cfg)

    # ------------------------------------------------------------ buttons of a node's page
    def _script(self, label, script, status=False):
        where = self._where(self._node())
        self._task(label, lambda: (self._t_script(where, script), status and self._t_status(where)))

    def api_health(self):
        self._script("Health check", ops.HEALTH)

    def api_install_health(self):
        self._task("Installing health check", self._t_install_health, self._where(self._node()))

    def api_logs(self):
        n = self._node()
        if self.logs:
            self.logs[1].set()
            self.logs = None
            return
        stop = threading.Event()
        mine = self.logs = (self.open_name, stop)
        self.log("\n== Live logs", "dim")

        def run():
            try:
                self._ensure_node(self._where(n)).run(forger.FORGER_LOGS if watch.role(n) == "forger" else ops.LOGS,
                                                      on_line=self.log, stop=stop)
            except Exception as e:  # noqa: BLE001
                self.log(f"!! {e}", "bad")
            self.log(">> live logs stopped", "dim")
            if self.logs is mine:
                self.logs = None
        self._thread(run)

    def _validator_of(self, n):
        addr = self._last(watch.node_name(n)).get("validator") or n.get("address") or ""
        if not forger.ADDR_RE.match(addr):
            raise Stop("No validator address in validators.json yet. Press Refresh, or set the forger up with this tool.")
        return addr

    def api_doctor(self):
        self._script("Doctor", forger.FORGER_DOCTOR.format(addr=self._validator_of(self._node())))

    def api_blocks(self):
        n = self._node()
        try:
            rn = self._relay_of(n)
        except RuntimeError:
            rn = None
        self._task("Blocks of the last 7 days", self._t_blocks, self._where(n), rn, self._validator_of(n))

    def api_fix(self, sure=False):
        addr = self._validator_of(self._node())
        if not sure:
            return self._confirm(
                "Fix first start", f"Reinstall the forger unit with --never-signed {addr}?\n\nOnly for a validator that has NEVER "
                "signed a block on this chain. heartwood checks it: the relay must be synced and show no block for the "
                "validator, or the forger refuses.\n\nIf it did sign before and the record was lost, do not use this: follow "
                "'Signed before and lost the record' in the docs.\n\nThe flag is removed again after the first block.",
                "Reinstall", "fix", True, sure=True)
        self._script("Installing the forger with --never-signed", forger.reinstall_unit_script(addr), True)

    def api_drop(self):
        self._script("Removing --never-signed", forger.DROP_NEVER_SIGNED, True)

    def api_start_forger(self):
        self._script("Starting forger", forger.FORGER_START, True)

    def api_update_ubuntu(self, password=None):
        n = self._node()
        if password is None:
            return self._confirm("Update Ubuntu", f"Ubuntu updates need sudo. Enter the password of {n['user']} (not stored).\n\n"
                                 "The update runs without prompts and keeps your existing config files.", "Update", "update_ubuntu",
                                 fields=[("password", "Password", "secret")])
        self._script("Updating Ubuntu", ops.with_password(ops.UPDATE_UBUNTU, password), True)

    def api_reboot(self, password=None):
        n = self._node()
        if password is None:
            linked = watch.role(n) == "forger" or self._linked_forger()
            return self._confirm("Reboot server", "Reboot the VPS now? The node is offline for about a minute and starts again on "
                                 "its own." + (" With a validator this can miss a slot." if linked else "")
                                 + f"\n\nEnter the password of {n['user']} for sudo (not stored).", "Reboot", "reboot", True,
                                 fields=[("password", "Password", "secret")])
        where, script = self._where(n), ops.with_password(ops.REBOOT, password)

        def t():
            try:
                self._t_script(where, script)
            except Exception:  # noqa: BLE001  the connection drops during the reboot
                pass
            self._drop(where)
            self.log(">> Reboot sent. Press Refresh in about a minute.", "warn")
        self._task("Rebooting", t)

    def api_reset_db(self, word=None):
        self._node()
        if word is None:
            return self._confirm("Reset the node database?", "This stops the relay, permanently deletes "
                                 "~/.local/share/heartwood/testnet/database and starts the relay again. The node then re-syncs "
                                 "the whole chain from the network.\n\nYour node key is not touched. Use this only if the database "
                                 "is corrupted or the release notes tell you to.", "Reset database", "reset_db", True,
                                 fields=[("word", "Type RESET to confirm", "text")])
        if word.strip() != "RESET":
            raise Stop("Not reset: the word was not RESET.")
        self._script("Resetting database", ops.RESET_DB)

    @staticmethod
    def _new_secret(new, again, least):
        if len(new) < least:
            raise Stop(f"The new one needs at least {least} characters.")
        if new != again:
            raise Stop("The two new entries are not the same.")
        if "\n" in new or "\r" in new:
            raise Stop("No line breaks, please.")

    def api_user_password(self, current=None, new="", again=""):
        n = self._node()
        if current is None:
            return self._confirm(f"Password of {n['user']}", f"Changes the login and sudo password of {n['user']} on {n['host']}. "
                                 f"At least {forger.MIN_USER_PASSWORD} characters. Save it in your password manager. The tool "
                                 "does not store it.", "Change", "user_password",
                                 fields=[("current", "Current password", "secret"), ("new", "New password", "secret"),
                                         ("again", "Repeat new password", "secret")])
        self._new_secret(new, again, forger.MIN_USER_PASSWORD)
        self._script(f"Changing the password of {n['user']}", ops.with_password(forger.user_password_script(n["user"], new), current))

    def api_key_passphrase(self, new=None, again=""):
        n = self._node()
        if watch.role(n) == "forger":
            fn = n
            try:
                rn = self._relay_of(n)
            except RuntimeError:
                rn = None
        else:
            fn, rn = self._linked_forger(), n
        if new is None:
            hosts = ([f"forger {fn['host']}: the consensus key and ~/heartwood-forger.pass"] if fn else []) + \
                ([f"relay {rn['host']}: the registered node key and ~/heartwood-node.pass (skipped if the relay still uses the "
                  "tool's own node key)"] if rn else [])
            return self._confirm("Change key passphrase", "Seals the validator key files under one new passphrase:\n\n- "
                                 + "\n- ".join(hosts) + "\n\nThe keys stay the same; nothing restarts. The wallet's own copies on "
                                 "your PC keep the old passphrase: keep both passphrases with those files.\n\n"
                                 f"At least {forger.MIN_KEY_PASSPHRASE} characters. The tool does not store it.", "Change",
                                 "key_passphrase", fields=[("new", "New passphrase", "secret"),
                                                           ("again", "Repeat new passphrase", "secret")])
        self._new_secret(new, again, forger.MIN_KEY_PASSPHRASE)
        self._task("Changing the key passphrase", self._t_key_passphrase, self._where(n), fn, rn, new)

    def _temp(self, name):
        d = ops.app_dir() / "out"
        shutil.rmtree(d, ignore_errors=True)    # nothing secret stays behind
        d.mkdir(mode=0o700)
        return d / name

    def _fetch(self, node, what):
        """Copy the node key or its passphrase here and hand it to the save dialog, which deletes the copy."""
        remote, name = ((".config/heartwood/testnet/node.key", "node.key") if what == "node.key"
                        else ("heartwood-node.pass", "heartwood-node.pass"))
        home, local = node.run('printf %s "$HOME"', env_pre=False)[1].strip(), self._temp(name)
        node.get(f"{home}/{remote}", local)
        self.effects.append({"save": {"path": str(local), "name": name}})

    def api_download(self, what):
        n = self._node()

        def t():
            self._fetch(self._ensure_node(self._where(n)), what)
            self.log("   Keep the node key and the passphrase in different places.", "warn")
        self._task("Downloading " + ("the node key" if what == "node.key" else "the passphrase"), t)

    # ------------------------------------------------------------ terminal
    def api_term_open(self, cols, rows):
        n = self._node()
        try:
            sh = self._ensure_node(self._where(n)).shell(int(cols), int(rows))
        except ops.UnknownHost as e:
            if not self._trust(e):
                raise Stop("Server key not trusted.") from None
            sh = self._ensure_node(self._where(n)).shell(int(cols), int(rows))
        self.ask_no += 1
        self.terms[self.ask_no] = sh
        return {"id": self.ask_no, "title": f"{n['user']}@{n['host']}"}

    def api_term_read(self, id):
        sh = self.terms.get(id)
        got = sh.read(1000) if sh else None
        return {"end": True} if got is None else {"data": base64.b64encode(got).decode()}

    def api_term_write(self, id, data):
        if id in self.terms:
            self.terms[id].write(data.encode())

    def api_term_resize(self, id, cols, rows):
        if id in self.terms:
            self.terms[id].resize(int(cols), int(rows))

    def api_term_close(self, id):
        sh = self.terms.pop(id, None)
        if sh:
            sh.close()

    # ------------------------------------------------------------ setup of a new node
    PLAIN = ("host", "port", "admin", "adminkey", "user", "harden", "link", "f_relay", "f_address", "f_ckey", "f_nkey")

    def _offer_resume(self):
        d = draft.load()
        if d and d.get("step"):
            self._post({"title": "Unfinished setup", "text": f"The {d['role']} setup of {d['fields'].get('host') or '?'} stopped at "
                        f"step {d['step'] + 1} ({d.get('saved')}).\n\n{RESUME_TEXT}", "ok": "Open", "cancel": "Later",
                        "call": "resume"})

    def api_resume(self):
        d = draft.load()
        self.api_setup_open(d["role"] if d else "relay")
        return {"go": "setup"}

    def api_setup_open(self, role):
        if self.setup_running:
            return
        if self.engine and self.setup_role == role and not self.engine.result.get("finished"):
            return
        self.engine = self.setup_failed = self.pending_draft = None
        self.setup_role, self.draft_step, self.setup_note = role, 0, ""
        self.form, self.secrets = {"port": "22", "admin": "root", "link": "wireguard", "harden": False}, {}
        relays = [watch.node_name(n) for n in self.cfg["nodes"] if watch.role(n) == "relay"]
        if role == "forger":
            self.form.update(f_relay=relays[0] if relays else "", f_address=self.cfg["validator"].get("address") or "")
        self.sout.clear()
        d = draft.load()
        if d and d["role"] == role:
            self.form.update({k: v for k, v in d["fields"].items() if k in self.PLAIN})
            self.secrets = dict(d.get("secrets") or {})
            self.draft_step = int(d.get("step") or 0)
        self._name_steps()
        if self.draft_step:
            self.pending_draft = d
            self.setup_failed = min(self.draft_step, len(self.steps) - 1)
            for i in range(self.setup_failed):
                self.steps[i][1] = "ok"
            self.setup_note = f"Unfinished setup restored. Continue goes on with step {self.setup_failed + 1}."

    def _cls(self):
        return forger.ForgerSetup if self.setup_role == "forger" else setup.Setup

    def _name_steps(self):
        eng = self._cls()({"harden": self.form.get("harden"), "link": self.form.get("link"),
                           "node_key": self.form.get("f_nkey")}, None, None, None)
        self.steps = [[title, "todo"] for _id, title, _fn in eng.steps]

    def _setup_page(self):
        done = bool(self.engine and self.engine.result.get("finished"))
        res = self.engine.result if self.engine else {}
        return {"role": self.setup_role, "form": self.form, "secrets": {k: bool(v) for k, v in self.secrets.items()},
                "relays": [watch.node_name(n) for n in self.cfg["nodes"] if watch.role(n) == "relay"], "steps": self.steps,
                "running": self.setup_running, "failed": self.setup_failed, "done": done, "note": self.setup_note,
                "node_id": res.get("node_id") or "", "stopping": bool(self.setup_stop and self.setup_stop.is_set())}

    def api_setup_form(self, fields):
        """What was typed. Secrets are kept sealed by the phone's key store."""
        if self.setup_running:
            return
        before = {k: self.form.get(k) for k in ("harden", "link", "f_nkey")}
        for k, v in fields.items():
            if k in draft.SECRET_KEYS:
                self.secrets[k] = v
            elif k in self.PLAIN:
                self.form[k] = v if k == "harden" else str(v)
        if not self.engine and not self.draft_step and before != {k: self.form.get(k) for k in before}:
            self._name_steps()
        self._save_draft()

    @staticmethod
    def _key_store(fn, text):
        try:
            return fn(text)
        except Exception as e:      # any Java exception
            raise OSError(f"the phone's key store: {e}") from e

    def _save_draft(self):
        if self.form.get("host") or self.form.get("user") or self.draft_step or any(self.secrets.values()):
            try:
                draft.save(self.setup_role, {k: v for k, v in self.form.items() if k in self.PLAIN}, self.secrets,
                           self.draft_step, self.engine.result if self.engine else (self.pending_draft or {}).get("result"))
            except OSError:
                pass

    def _picked(self):
        d = ops.app_dir() / "picked"
        d.mkdir(mode=0o700, exist_ok=True)
        return d

    def api_picked(self, field, path, name):
        """A file chosen on the phone; path is a private copy of it. Key files keep their names."""
        if field == "settings":
            return self._confirm("Import settings", f"Password of {name} (the one chosen at the export).", "Open", "import_read",
                                 fields=[("password", "Password", "secret")], path=path)
        if field not in ("adminkey", "f_ckey", "f_nkey"):
            return None
        name = re.sub(r"[^A-Za-z0-9._-]", "_", name)[-64:] or "key"
        folder = self._picked() / field
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(mode=0o700)
        shutil.move(path, folder / name)
        self.api_setup_form({field: str(folder / name)})

    def api_unpick(self, field):
        shutil.rmtree(self._picked() / field, ignore_errors=True)
        self.api_setup_form({field: ""})

    def _setup_params(self):
        f, s = self.form, self.secrets
        if s.get("pw1", "") != s.get("pw2", "") or s.get("pw1", "") != s.get("pw1", "").strip():
            raise Stop("The two passwords for the new user are not the same (or have spaces at the start or end).")
        try:
            port = int(f.get("port") or 22)
        except ValueError:
            raise Stop("SSH port must be a number.") from None
        ops.ensure_key(self.cfg["key"])
        host = (f.get("host") or "").strip()
        if host and not sync.HOST_RE.fullmatch(host):
            raise Stop("The VPS address is not an address.")
        p = dict(host=host, port=port, admin_user=(f.get("admin") or "root").strip(), admin_password=s.get("rootpw", ""),
                 admin_key=f.get("adminkey") or "", user=(f.get("user") or "").strip(), user_password=s.get("pw1", ""),
                 key=self.cfg["key"], harden=bool(f.get("harden")))
        if self.setup_role == "forger":
            p.update(relay=self._by_name(f.get("f_relay")) or {}, relay_name=f.get("f_relay"), link=f.get("link"),
                     relay_sudo=s.get("relaypw", ""), address=(f.get("f_address") or "").strip(), consensus_key=f.get("f_ckey") or "",
                     node_key=f.get("f_nkey") or "", key_pass=s.get("kpass", ""))
            for k in ("consensus_key", "node_key"):
                if p[k] and not Path(p[k]).is_file():
                    raise Stop("Choose the key file again: the copy on this phone is gone.")
        return p

    def api_setup_start(self, fields=None, sure=False):
        """Start from the first step, or from the saved step of an unfinished setup."""
        if self.setup_running:
            return None
        self.api_setup_form(fields or {})
        p = self._setup_params()
        eng = self._cls()(p, self.sout.add, self._step_state, self._ask_trust)
        eng.validate()
        first = self.setup_failed or 0
        if not sure:
            if first:
                text = f"Continue the setup of {p['host']} with step {first + 1}: {eng.steps[first][1]}?"
            elif self.setup_role == "forger":
                text = (f"Set up a forger as {p['user']} on {p['host']}, using the relay {p['relay_name']}?\n\nThe tool will update "
                        "Ubuntu, create the user, close every port but SSH, reboot once, install and verify heartwood, "
                        + ("build a WireGuard tunnel to the relay, " if p["link"] == "wireguard" else "") +
                        "let the relay admit the forger (it restarts once), copy the consensus key and its passphrase, and start "
                        "the forger (with --never-signed if this validator has no signing record yet).\n\nOne consensus key on "
                        "exactly one forger: make sure no other forger or core runs this validator.")
            else:
                text = (f"Set up {p['user']} on {p['host']}?\n\nThe tool will update Ubuntu, create the user, turn on the firewall, "
                        "reboot the server once, install and verify heartwood, create a node key and start the relay.\n\nUse this "
                        "on a fresh VPS. An existing node key on the server is never overwritten.")
            return self._confirm("Set up new node", text, "Continue" if first else "Start setup", "setup_start", sure=True)
        old = self.engine.result if self.engine else (self.pending_draft or {}).get("result")
        tag = self.engine.tag if self.engine else None
        if first:
            eng.result.update(old or {})
            eng.tag = tag
        else:
            self.sout.clear()
        self.engine, self.pending_draft = eng, None
        self.steps = [[t, "ok" if i < first else "todo"] for i, (_id, t, _f) in enumerate(eng.steps)]
        self.setup_running, self.setup_failed, self.setup_stop = True, None, threading.Event()
        self.setup_note = "Setup running. You can use other apps meanwhile."
        self.draft_step = first
        self._save_draft()
        self._work()

        def run():
            try:
                failed = eng.run(first, self.setup_stop)
            except Exception as e:  # noqa: BLE001
                self.sout.add(f"!! {e}")
                failed = first
            self._setup_done(failed)
        self._thread(run)
        return None

    def _step_state(self, i, st):
        self.steps[i][1] = st
        if st in ("ok", "fail"):
            self.draft_step = i + 1 if st == "ok" else i
            self._save_draft()

    def _setup_done(self, failed):
        eng, self.setup_running, self.setup_failed = self.engine, False, failed
        p, name = eng.p, f"{eng.p['user']}@{eng.p['host']}"
        if failed is None:
            draft.clear()
            shutil.rmtree(self._picked(), ignore_errors=True)   # the key files are on the servers now
            self.secrets, self.draft_step = {}, 0
            extra = {"role": self.setup_role}
            if self.setup_role == "forger":
                extra.update(relay=p["relay_name"], address=p["address"], link=p["link"])
                self.cfg["validator"].setdefault("address", p["address"])
            n = watch.upsert_node(self.cfg, p["host"], p["port"], p["user"], p["key"], **extra)
            name = watch.node_name(n)
            ops.save_config(self.cfg)
            self._thread(self._read_status, name)
            if self.setup_role == "forger":
                self.setup_note = ("Forger set up. " + ("First start with --never-signed: the tool removes the flag after the first "
                                   "block (keep alerts on, or use the forger page)." if eng.result.get("never_signed") else
                                   "Signing record found: normal start.")
                                   + ("" if eng.result.get("registered", True) else " Not registered yet: register in the Desktop Wallet."))
            else:
                self.setup_note = "Setup complete. Save the node key and the passphrase to two different places."
        else:
            self.setup_note = f"Stopped at step {failed + 1}. Fix the cause shown below, then continue."
        self._event(name, "ok" if failed is None else "bad",
                    f"{self.setup_role.capitalize()} set up" if failed is None else f"Setup stopped at step {failed + 1}")
        if not self.visible:
            self.host.notify("ok" if failed is None else "bad", "Setup complete" if failed is None else "Setup stopped", self.setup_note)
        self._work()

    def api_setup_stop(self):
        if self.setup_stop:
            self.setup_stop.set()
            self.setup_note = "Stopping after the current step..."

    def api_setup_forget(self, sure=False):
        if self.setup_running:
            raise Stop("Stop the setup first.")
        if not sure:
            return self._confirm("Forget this setup?", "The form starts empty. Nothing changes on the server.", "Forget",
                                 "setup_forget", True, sure=True)
        draft.clear()
        shutil.rmtree(self._picked(), ignore_errors=True)
        self.engine, role = None, self.setup_role
        self.api_setup_open(role)
        return {"reload": True}

    def api_setup_save(self, what):
        eng = self.engine
        if not (eng and eng.result.get("finished")):
            raise Stop("The setup is not finished.")
        if what == "report":
            f = self._temp(f"iceroot-node-{eng.p['host']}.txt")
            f.write_text(eng.report(), "utf-8")
            return {"save": {"path": str(f), "name": f.name}}
        self._task("Downloading", lambda: self._fetch(eng._user(), what), out=self.sout)
        return None

    def api_setup_node(self):
        p = self.engine.p
        return {"go": "node", "name": watch.node_name(self._saved((p["host"], int(p["port"]), p["user"])))}

    # ------------------------------------------------------------ validator
    def _v_relay(self):
        n = self._by_name(self.cfg["validator"].get("node"))
        if n and watch.role(n) == "forger":
            n = self._by_name(n.get("relay"))
        n = n or next((x for x in self.cfg["nodes"] if watch.role(x) == "relay"), None)
        return n

    def _validator_page(self):
        va, al = self.cfg["validator"], self.cfg["alerts"]
        if not va.get("address"):
            va["address"] = next((n["address"] for n in self.cfg["nodes"] if n.get("address")), "")
        n = self._v_relay()
        on = bool(al.get("validator"))
        line = self.v_line if on and self.v_line else (
            "Alerts when the validator registers, gains or loses its seat, moves 5+ ranks, changes status or the forger stops "
            "attesting." if not on else "Fill in the validator account address or name." if not (va.get("address") or va.get("name"))
            else f"On: checked with the relay every {al.get('interval', 5)} min.")
        return {"clock": valid.clock_text(time.time()), "relays": [watch.node_name(x) for x in self.cfg["nodes"] if watch.role(x) == "relay"],
                "node": watch.node_name(n) if n else "", "form": {"name": va.get("name") or "", "p2p": va.get("p2p") or "", "address": va.get("address") or ""},
                "watch": on, "line": line, "steps": [[k, t, bool(va["checks"].get(k))] for k, t in valid.STEPS],
                "views": valid.VIEWS, "links": [t for t, _u in valid.LINKS]}

    def api_v_set(self, key, value):
        va = self.cfg["validator"]
        if key in ("node", "address", "name", "p2p"):
            va[key] = str(value).strip()
        elif key.startswith("step_"):
            va["checks"][key[5:]] = bool(value)
        elif key == "watch":
            self.cfg["alerts"]["validator"] = bool(value)
            n = self._v_relay()
            if value and n:
                va["node"], n["watch"] = watch.node_name(n), True
                if not self.cfg["alerts"].get("enabled"):
                    self.cfg["alerts"]["enabled"] = True
                    self._sync_watch()
                self._thread(self.background_check)
        ops.save_config(self.cfg)
        return {"permission": True} if key == "watch" and value else None

    def api_v_text(self, view):
        n = self._v_relay()
        return {"text": valid.text(view, n["host"] if n else "", self.cfg["validator"], self.cfg["validator"].get("node_id"), self.v_proof)}

    def api_v_link(self, text):
        va = self.cfg["validator"]
        return {"open": dict(valid.LINKS).get(text) or valid.explorer(va.get("name"), va.get("address"))}

    def _v_task(self, label, fn):
        n = self._v_relay()
        if not n:
            raise Stop("Add a relay node first.")
        self._task(label, lambda: fn(n, self._ensure_node(self._where(n))), out=self.vout)

    def api_v_proof(self):
        def fn(n, node):
            proof, nid = valid.sync_proof(n, node, int(self.cfg["validator"].get("p2p") or 17668), self.vout.add, "this phone")
            if nid:
                self.cfg["validator"]["node_id"] = nid
            if proof:
                self.v_proof = proof
                if proof["ok"]:
                    self.vout.add(">> Sync proof valid. The Discord application is ready to copy.", "ok")
                    self.cfg["validator"]["checks"]["synced"] = True
            ops.save_config(self.cfg)
        self._v_task("Sync proof", fn)

    def api_v_doctor(self):
        def fn(_n, node):
            rc, _ = node.run("heartwood doctor --network testnet --profile onboarding", on_line=self.vout.add)
            self.vout.add(f">> doctor finished (exit {rc})", "ok" if rc == 0 else "warn")
            self.vout.add("   UNKNOWN on some checks, and WARN for an API on loopback only, are expected.", "dim")
        self._v_task("Doctor, onboarding profile", fn)

    def api_v_status(self):
        va = self.cfg["validator"]
        if not (va.get("address") or va.get("name")):
            raise Stop("Fill in the validator account address (or name) first.")

        def fn(_n, node):
            for step in valid.status(node, va.get("address"), va.get("name"), self.vout.add):
                va["checks"][step] = True
            ops.save_config(self.cfg)
        self._v_task("Validator status", fn)

    # ------------------------------------------------------------ settings
    def _settings_page(self):
        al = self.cfg["alerts"]
        pub = Path(self.cfg["key"] + ".pub")
        return {"alerts": {k: al.get(k) for k in ("enabled", "interval", "behind", "disk", "release", "disk_pct")},
                "behind_blocks": watch.BEHIND_BLOCKS, "countdown": bool(self.cfg.get("countdown")), "theme": self.cfg["theme"],
                "key": pub.read_text().strip() if pub.exists() else "",
                "nodes": [[watch.node_name(n), watch.role(n), bool(n.get("watch"))] for n in self.cfg["nodes"]],
                "more": [[a, (self.seats.snap.get("all") or {}).get(a, {}).get("name") or a] for a in self._more()]}

    def api_alerts(self, **values):
        al = self.cfg["alerts"]
        for k, v in values.items():
            if k == "interval":
                al[k] = min(60, max(5, int(v)))
            elif k in ("enabled", "behind", "disk", "release"):
                al[k] = bool(v)
            elif k == "countdown":
                self.cfg["countdown"] = bool(v)
        ops.save_config(self.cfg)
        self._sync_watch()
        if values.get("enabled") or values.get("countdown"):
            self.feed.wake.set()
            self._thread(self.background_check)
            return {"permission": True}
        return None

    def api_watch_named(self, name, on):
        n = self._by_name(name)
        if n:
            n["watch"] = bool(on)
            ops.save_config(self.cfg)

    def api_make_key(self):
        ops.ensure_key(self.cfg["key"])

    def api_changelog(self):
        text = (ops.HERE / "CHANGELOG.md").read_text("utf-8")
        return {"text": "\n## ".join(text.split("\n## ")[1:4])}

    def api_export(self, keys=True, password=None, again=""):
        if password is None:
            return self._confirm("Export settings", "One file with your nodes, the validator page and the alert rules"
                                 + (", and the SSH keys that open your servers" if keys else "") + ".\n\nIt is encrypted with the "
                                 "password you choose here. You need the password to import it."
                                 + (" Whoever has the file and the password can log in to your servers: delete the file after the "
                                    "import." if keys else "") + f"\n\nAt least {sync.MIN_PASSWORD} characters. The tool does not store it.",
                                 "Export", "export", fields=[("password", "Password for the file", "secret"),
                                                             ("again", "Repeat the password", "secret")], keys=keys)
        if password != again:
            raise Stop("The two passwords are not the same.")
        blob = sync.pack(sync.collect(self.cfg, f"the Android app {self.version}", keys), password)
        f = self._temp(sync.file_name())
        f.write_bytes(blob)
        return {"save": {"path": str(f), "name": f.name}}

    def api_import_read(self, path, password):
        with open(path, "rb") as f:
            self.incoming = sync.read(f.read(sync.MAX_FILE + 1), password)
        os.unlink(path)
        return self._confirm("Import settings", sync.preview(self.cfg, self.incoming), "Import", "import_apply")

    def api_import_apply(self):
        if self.busy or self.setup_running:
            raise Stop("Wait until the running task has ended.")
        said, self.incoming = sync.apply(self.cfg, self.incoming), None
        ops.save_config(self.cfg)
        self._sync_watch()
        self._thread(self.background_check, True)
        self._tell("Settings imported", "\n".join(said))
        return {"go": "home"}

    # ------------------------------------------------------------ updates of the app
    def _look_for_updates(self, manual=False):
        self.looked = time.time()
        try:
            rel = upd.latest()
        except Exception as e:  # noqa: BLE001  offline or no release
            if manual:
                self.update_text = f"Could not reach GitHub: {e}"
            return
        if rel["version"] and upd.is_newer(rel["version"], self.version) and upd.APK in rel["assets"]:
            self.tool_rel, self.update_text = rel, f"Version {rel['version']} is available (you have {self.version})."
        elif manual:
            self.update_text = f"You have the latest version ({self.version})."

    def api_update_check(self):
        self._thread(self._look_for_updates, True)

    def api_update(self):
        rel = self.tool_rel
        if not rel:
            return
        if self.setup_running or self.pending:
            raise Stop("Finish the running setup or restart first.")

        def prog(got, total):
            self.update_text = f"Downloading version {rel['version']}... " + (f"{got * 100 // total}%" if total else f"{got // 1048576} MB")

        def run():
            try:
                tempfile.tempdir = str(self._temp("x").parent)
                apk = upd.fetch_installer(rel, prog, name=upd.APK)
                self.update_text = "Checksum OK. Android asks you to install it."
                self.effects.append({"install": str(apk)})
            except Exception as e:  # noqa: BLE001
                self.update_text = f"Update failed: {e}"
            finally:
                tempfile.tempdir = None
        self._thread(run)
