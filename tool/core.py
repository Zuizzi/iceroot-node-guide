"""Slotwatch - everything behind the screens, for Windows and Android.

The page (ui/app.js) asks for state() about once a second and calls the methods named api_* when a button is
pressed. What happens on the servers is in node_*.py. What the two systems do in different ways is in host: App.kt on Android,
iceroot_node_tool.pyw on Windows.

An api_* method returns None or a dict. {"confirm": {...}} makes the page ask first and then call another method,
{"error": text} shows a message, {"save": {...}} lets the user save a file, {"open": url} opens a page.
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
import node_net as net
import node_ops as ops
import node_setup as setup
import node_slots as slots
import node_sync as sync
import node_update as upd
import node_rewards as rewards
import node_seats as seats
import node_validator as valid
import node_watch as watch
from node_flows import Flows, hm, when
from node_net import UNIT
from node_payout_history import History, view as payout_history
from node_payout_setup import PHRASE_TEXT, PayoutFlows

LOG_LINES = 3000
REREAD = 20               # seconds after which an open node page reads its node again
REREAD_HOME = 60
NODE_SCREENS = ("node", "version", "log")
UPDATE_EVERY = 6 * 3600
RESUME_TEXT = "Open it again with everything you filled in, and continue from that step?"


class Stop(Exception):
    """A message for the user instead of the action."""


def _tag(text):
    """Color of an output line."""
    low = text.lower()
    return ("ok" if "[ ok ]" in low or text.startswith(">> ") and "done" in low or text.startswith("OK ") or "setup complete" in low else
            "bad" if text.startswith(("!!", "FAIL")) or "[fail]" in low or " error" in low else
            "warn" if "[warn]" in low or text.startswith("WARN") else "me" if text.lstrip().startswith(">> ") else "")


def about(seconds):
    """A time to read in a sentence."""
    return f"{seconds} seconds" if seconds < 100 else f"{round(seconds / 60)} minutes"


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


class Core(PayoutFlows, Flows):
    """host: seal(text), unseal(text), notify(level, title, text), work(label or ""), watch(on, minutes, checks), version().
    On a phone also store(): True when Google Play updates the app. On a PC also desktop = True, autostart(on), install(path) and can_install()."""

    def __init__(self, folder, host):
        os.environ["APPDATA"] = str(folder)
        self.host = host
        self.version = str(host.version())
        self.desktop = bool(getattr(host, "desktop", False))
        self.store = not self.desktop and bool(host.store())      # Google Play updates this app
        self.device = "PC" if self.desktop else "phone"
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
        self.tool_rel, self.site = None, upd.site()
        self.update_text = ""
        self.logs = None           # (node name, stop event)
        self.local = threading.local()     # .node: whose output a thread writes
        self.outs, self.tasks, self.stats = {}, {}, {}
        self.screen, self.v_who, self.busy_node = "home", "", ""
        self.asks = {}
        self.ask_no = 0
        self.effects = []
        self.lock = threading.RLock()
        self.sout, self.vout = Output(), Output()
        self.node_last, self.node_old, self.node_problems = {}, self._load_last(), {}
        self.v_proof, self.v_line = None, ""
        self.terms = {}
        # setup
        self.engine = self.setup_failed = self.setup_stop = self.pending_draft = None
        self.setup_running, self.setup_role, self.draft_step = False, "relay", 0
        self.setup_note, self.form, self.secrets, self.steps = "", {}, {}, []
        self.visible, self.working, self.checked = False, None, 0
        self.pay_reading = False
        self.pay_history, self.pay_looking, self.pay_error = None, False, ""
        self.feed_addr = ""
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
    def _here(self):
        """Name of the node that this thread works on."""
        name = getattr(self.local, "node", None)
        return self.open_name if name is None else name

    def _out(self, name):
        """Each node has its own output, so that lines of two nodes never mix."""
        return self.outs.setdefault(name, Output())

    def log(self, text, tag=None):
        self._out(self._here()).add(text, tag)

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

    def _address_of(self, n):
        """The validator whose slots count for a restart of n: the forger's own, or that of the relay's forger."""
        if n and watch.role(n) == "relay":
            n = next((x for x in self.cfg["nodes"] if watch.role(x) == "forger" and self._is_relay_of(n, x)), None)
        return (n or {}).get("address") or ""

    def _is_relay_of(self, rn, fn):
        try:
            return self._relay_of(fn)["host"] == rn["host"]
        except RuntimeError:
            return False

    def _my_address(self):
        """The validator whose history the feed reads."""
        if self.visible and self.screen == "validator" and self.v_who in self._own():
            return self.v_who
        n = self._current_node()
        return self._address_of(n) or next((x["address"] for x in self.cfg["nodes"] if x.get("address")), "") or \
            self.cfg["validator"].get("address") or next(iter(self._more()), "")

    def _view_of(self, n):
        """The slot view for a restart of n. It does not depend on what the screen shows."""
        return slots.view({**self.feed.snap, "address": self._address_of(n)}, time.time())

    def _got_status(self, fields, role, d):
        n = self._saved(fields)
        if n:
            self._keep(n, d)

    def _show_latest(self):
        pass

    def _home_events(self):
        pass

    def _title(self, name):
        """What the app calls a node. Its address stays out of titles, messages and the start screen."""
        n = self._by_name(name)
        if not n:
            return name
        same = [watch.node_name(x) for x in self.cfg["nodes"] if watch.role(x) == watch.role(n)]
        return watch.role(n).capitalize() + (f" {same.index(name) + 1}" if len(same) > 1 else "")

    def _plain(self, text):
        """text with the nodes' titles instead of their addresses."""
        for n in self.cfg["nodes"]:
            name = watch.node_name(n)
            for was in (f"{watch.role(n).capitalize()} {name}", f"{watch.role(n)} {name}", name):
                text = text.replace(was, self._title(name))
        return text

    def _say_result(self, good, title, text):
        self._post({"title": title, "text": self._plain(text), "ok": "Done", "cancel": "", "good": bool(good), "log": self._here()})
        if not self.visible:
            self.host.notify("ok" if good else "bad", title, self._plain(text))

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
        """fields: (key, label, "secret" or "text"), or dicts as in node_payout_setup; their values are added to the arguments of call."""
        return {"confirm": {"title": title, "text": text, "ok": ok, "call": call, "args": args, "danger": danger,
                            "fields": [f if isinstance(f, dict) else dict(zip(("key", "label", "kind"), f)) for f in fields]}}

    # ------------------------------------------------------------ tasks
    def _task(self, label, fn, *a, out=None, done=None, show=False):
        """Run fn in a thread. One at a time.
        done(what fn returned) gives (good, title, text) to say at the end. show: its output is the result, the page opens it."""
        here = self._here()
        with self.lock:
            if self.busy:
                raise Stop(f"{self.busy} is still running.")
            self.busy, self.busy_node = label, here if out is None else ""
        say = (out or self._out(here)).add
        say(f"\n== {label}  {time.strftime('%H:%M:%S')}", "dim")
        self.tasks[here] = {"label": label, "state": "run", "at": time.time()}
        self._work()

        def run():
            self.local.node = here
            why = told = None
            try:
                for _ in range(4):      # an upgrade of a pair can meet more than one new server
                    try:
                        got = fn(*a)
                        told = done(got) if done else None
                        break
                    except ops.UnknownHost as e:
                        if not self._trust(e):
                            why = "The server's key was not trusted, so nothing was done."
                            break
            except Exception as e:  # noqa: BLE001
                why = str(e) or e.__class__.__name__
                if "Authentication failed" in why:
                    why += " Check the user name, or use Key login on the server page."
            finally:
                if why:
                    say("!! " + why, "bad")
                self.tasks[here] = {"label": label, "state": "bad" if why or (told and not told[0]) else "ok", "at": time.time()}
                self.busy = self.busy_node = ""
                self._work()
            seen = self.visible and self.screen in ("log", "guide", "setup") if show or out else False
            if why and not seen:
                self._say_result(False, f"{label}: not done", why)
            elif told and not seen:
                self._say_result(*told)
        self._thread(run)
        return {"go": "log"} if show else None

    def _work(self):
        """Tell the system whether something runs that must go on with the screen off."""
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
        where, before = self._where(n), getattr(self.local, "node", None)
        self.reading.add(where)
        self.local.node = name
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
            self.local.node = before

    # ------------------------------------------------------------ once a second
    def _ticks(self):
        while True:
            try:
                addr = self._my_address()
                if addr != self.feed_addr:
                    self.feed_addr = addr
                    self.feed.wake.set()
                self._look_own()
                self._run_pending()
                self._look_again()
                if self.visible and time.time() - getattr(self, "looked", 0) > UPDATE_EVERY:
                    self._thread(self._look_for_updates)
            except Exception as e:  # noqa: BLE001 - the next second tries again
                self.log(f"!! {e}")
            time.sleep(1)

    def _look_again(self):
        """What is on the screen stays fresh by itself. The connections are open already, so a look costs little."""
        if not self.visible or self.busy:
            return
        n, now = self._current_node(), time.time()
        if self.screen in NODE_SCREENS and n:
            if now - self.node_last.get(self.open_name, (now, None))[0] > REREAD:
                self._thread(self._read_status, self.open_name)
        elif self.screen == "validator" and self.v_who and self._pay_relay():
            name = watch.node_name(self._pay_relay())
            if now - self.node_last.get(name, (0, None))[0] > REREAD_HOME:
                self._thread(self._read_status, name)
        elif self.screen == "home" and now - self.checked > REREAD_HOME:
            self.checked = now
            self._thread(self.background_check, True)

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

    def api_mini(self):
        """The small window of the slot countdown on a PC."""
        bad = [self._title(name) for name, pr in list(self.node_problems.items()) if pr]
        return {"hero": self._hero(self._slot_view()), "theme": self.cfg["theme"], "bad": f"{', '.join(bad)}: needs a look" if bad else ""}

    def ongoing(self):
        """[title, text, due]: the lasting notification. due: time of your slot, or 0."""
        v = self._slot_view() if self.cfg.get("countdown") else None
        due = int(v["due"]) if v and v["state"] == "before" else 0
        bad = [name for name, pr in list(self.node_problems.items()) if pr]
        n = sum(bool(x.get("watch")) for x in self.cfg["nodes"])
        text = (f"{', '.join(map(self._title, bad))}: needs a look." if bad else f"Watching {n} node{'' if n == 1 else 's'}."
                + (f" Checked at {hm(self.checked)}." if self.checked else ""))
        title = "Slotwatch"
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
        self._out(node).add(f"{'!!' if level == 'bad' else '>>'} [alert] {title}{': ' + text if text else ''}",
                            {"bad": "bad", "ok": "ok"}.get(level, "warn"))
        who, text = self._title(node), self._plain(text)
        self.host.notify(level, title, f"{who}: {text}" if text else who)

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

    def state(self, screen="home", out=0, name=None, who=None):
        """name: the node that the page shows. who: the validator that it shows."""
        with self.lock:
            effects, self.effects = self.effects, []
        self.screen = screen
        if who is not None:
            self.v_who = who
        ask = next(iter(list(self.asks.values())), None)
        s = {"version": self.version, "unit": UNIT, "desktop": self.desktop, "store": self.store, "busy": self.busy, "busy_node": self.busy_node, "theme": self.cfg["theme"], "effects": effects,
             "ask": {k: x for k, x in ask.items() if k not in ("done", "call", "args")} if ask else None,
             "update": self.tool_rel["version"] if self.tool_rel else "", "update_text": self.update_text, "site": self.site,
             "setup_running": self.setup_running, "nets": net.choices()}
        if screen == "home":
            s.update(**self._home())
        elif screen in NODE_SCREENS and self._current_node() and name in (None, self.open_name):
            s.update(node=self._node_page())
            if screen == "log":
                s.update(out=self._out(self.open_name).since(out), task=self._task_words())
        elif screen == "setup":
            s.update(setup=self._setup_page(), out=self.sout.since(out))
        elif screen == "validator":
            s.update(validator=self._validator_page())
        elif screen == "guide":
            s.update(guide=self._guide_page(), out=self.vout.since(out))
        elif screen in ("settings", "alerts", "countdown", "tracked", "move", "sshkey", "about"):
            s.update(settings=self._settings_page())
        return s

    def _task_words(self):
        """(what runs or ran last on the open node, its color)"""
        if self.logs and self.logs[0] == self.open_name:
            return "Live", "ok"
        t = self.tasks.get(self.open_name)
        if not t:
            return "", "mute"
        return {"run": (f"{t['label']}...", "warn"), "ok": (f"{t['label']}: done at {hm(t['at'])}", "ok"),
                "bad": (f"{t['label']}: not done", "brick")}[t["state"]]

    def _hero(self, v, name=""):
        """The countdown: a word above it, the big one, a line under it, and the cells of the round."""
        s, whose = self.feed.snap, f"{name}'s " if name else "Your "
        cells = v and {k: v[k] for k in ("round", "pos", "seats", "cells", "state")} | {"mines": v.get("mines") or ([v["mine"]] if v["mine"] else [])}

        def out(top, big, color, line):
            return {"top": top, "big": big, "color": color, "line": line, "view": cells}
        if v is None:
            return out("Slot times", "Not available", "ink", "The public testnet API does not answer.") if s.get("error") else \
                out("Slot times", "Reading", "mute", "One moment...")
        st, after = v["state"], f"Next round in {slots.clock_text(v['round_left'])}"
        place = f"slot {v['mine']} of {v['seats']}"
        if st == "before":
            return out(f"{whose}slot in", slots.clock_text(v["left"]), "slot", f"At {hm(v['due'])}, {place}")
        if st == "now":
            return out(f"{whose}slot is", "Now", "slot", place.capitalize())
        if st == "after" and v["block"]:
            return out(f"{whose}block is", "Made", "ink", f"{v['block']:,}. {after}")
        if st == "after":
            return out(f"{whose}slot was", "Missed", "miss", after) if v["missed"] else \
                out(f"{whose}slot is", "Over", "ink", "Its block is not on the chain yet")
        if st == "noseat":
            return out(f"Round {v['round']:,}", "No slot" if self._own() else f"{v['pos']} of {v['seats']}", "ink", after)
        return out(f"Round {v['round']:,}", "New", "ink", "Reading the new order...")

    def _last(self, name):
        ts, d = self.node_last.get(name, (None, None))
        return (self.node_old.get(name) if ts is None else d) or {}

    def _rows(self, n):
        """All recorded checks of a node. Read again only after a new one."""
        p = watch.history_path(n)
        at = p.stat() if p.exists() else None
        key = (at.st_mtime_ns, at.st_size) if at else None
        old = self.stats.get(str(p))
        if not old or old[0] != key:
            old = self.stats[str(p)] = key, watch.load(n)
        return old[1]

    def _day(self, n):
        """The last 24 hours of a node: {"up": "100% up, 24 h" or "", "most": blocks behind, "bars": half hours}."""
        now, bars, most = time.time(), [None] * 48, None
        rows = [r for r in self._rows(n) if r["ts"] >= now - 86400]
        for r in rows:
            i = max(0, min(47, int((r["ts"] - now + 86400) // 1800)))
            if r["netheight"] is not None and r["height"] is not None:
                behind = max(0, r["netheight"] - r["height"])
                bars[i], most = max(bars[i] or 0, behind), max(most or 0, behind)
        up = watch.summary(rows).get("uptime") if len(rows) > 1 else None
        return {"up": "" if up is None else f"{100 if up == 100 else min(99.9, round(up, 1)):g}% up, 24 h", "most": most, "bars": bars}

    def _pill(self, n):
        """(word, color, what is wrong) for a node."""
        word, color, why = self._node_state(n)
        d = self._last(watch.node_name(n))
        if color == "ok" and watch.role(n) == "relay":
            return "In sync", color, why
        if color == "ok":
            if d.get("link") and d["link"] != "up":
                return "No relay link", "brick", "The forger does not reach its relay."
            if d.get("refuse") and forger.signing_state(d)[0] == "ok":
                return "Not signing", "brick", "The forger refuses to sign. Last refusal: " + d["refuse"][:90]
            v = self._view_of(n)
            return ("No seat", "mute", "") if v and v["state"] == "noseat" else ("Signing", color, "")
        return word, color, self._plain(why) if why else ("" if color != "brick" else
                                                          "The service does not run." if word == "Stopped" else why)

    def _node_line(self, n, word):
        """One line about a node on the start screen."""
        d, name = self._last(watch.node_name(n)), watch.node_name(n)
        ok, total = watch.peers_split(d.get("peers"))
        out = word
        if word == "In sync" and total != "":
            out += f", {ok} of {total} peers"
        elif watch.role(n) == "forger" and word == "Signing" and self.feed.snap.get("own") and self.feed.snap.get("address") == n.get("address"):
            out += f", last block {when(self.feed.snap['own'][0][0])}"
        elif word == "Checking..." and name in self.node_old:
            out = "Checking"
        return out + (". Restart the server" if d.get("reboot") == "yes" else "")

    def _home(self):
        own, now = self._own(), time.time()
        nodes = sorted(self.cfg["nodes"], key=lambda n: (watch.role(n) != "relay", watch.node_name(n)))
        pills = [self._pill(n) for n in nodes]
        rows = [{"name": watch.node_name(n), "title": self._title(watch.node_name(n)), "role": watch.role(n), "line": why if color == "brick" and why else
                 self._node_line(n, word), "color": color} for n, (word, color, why) in zip(nodes, pills)]
        bad = [r for r in rows if r["color"] == "brick"]
        times = [self.node_last[r["name"]][0] for r in rows if r["name"] in self.node_last]
        cards = [seats.card(a, self.feed.snap, self.seats.snap, now) for a in own]
        lost = [c for c in cards if c["color"] == "brick"]
        title = (f"{bad[0]['title']} needs a look" if len(bad) == 1 else f"{len(bad)} nodes need a look" if bad else
                 f"{lost[0]['name']} needs a look" if lost else "Checking" if len(times) < len(rows) else
                 "Starting up" if any(r["color"] == "warn" for r in rows) else "All good" if rows or own else "Welcome")
        v, name = self._next_view(slots.view({**self.feed.snap, "address": own[0] if own else ""}, now))
        return {"title": title, "checked": hm(min(times)) if len(times) == len(rows) and rows else "", "hero": self._hero(v, name),
                "own": cards, "cards": rows, "events": self._happened(2), "alerts": bool(self.cfg["alerts"].get("enabled"))}

    def _called(self, name, title):
        """What follows an event: the node, unless the event names it already."""
        who = self._title(name)
        return "" if who.split(" ")[0].lower() in title.lower() else f" ({who})"

    def api_events(self):
        return {"events": [[a, self._plain(b), c] for a, b, c in self._happened(100)]}

    def _guard_line(self, n, v):
        """(text, color, can a waiting restart be cancelled) under the buttons of a node."""
        role, p = watch.role(n), self.pending
        if p and p["node"] == watch.node_name(n):
            return f"{p['label']} waits for a safe moment. {self._wait_words(v, p['needs'])}", "warn", True
        if not self._slots_count(n):
            return "No forger uses this relay, so you can restart it any time.", "mute", False
        if v is None:
            return "Slot times are not here yet.", "mute", False
        if v["state"] == "noseat":
            return ("Safe to restart, no slot this round." if self._address_of(n) else "The validator's address is not known yet."), "mute", False
        if slots.safe(v, slots.RESTART_NEEDS):
            return f"Safe to restart until {hm(time.time() + v['free'] - slots.RESTART_NEEDS)}", "mute", False
        return f"A restart now could miss {'your' if role == 'forger' else 'the forger' + chr(39) + 's'} slot.", "warn", False

    def _node_page(self):
        n, name = self._current_node(), self.open_name
        role, d, v, up = watch.role(n), self._last(name), self._view_of(n), self._can_upgrade()
        ver, day, last = ops.installed_version(d) or "", self._day(n), self.node_last.get(name)
        h, disk = d.get("height"), watch._num(d.get("disk"))
        p = {"name": name, "title": self._title(name), "role": role, "host": n["host"], "port": n["port"], "user": n["user"],
             "network": net.of(n).label, "watch": bool(n.get("watch")), "alerts": bool(self.cfg["alerts"].get("enabled")), "relay": n.get("relay") or "",
             "pill": self._pill(n), "guard": self._guard_line(n, v), "version": ver, "latest": self.latest["tag"] if self.latest else "",
             "known": bool(self.latest), "can_upgrade": up, "pair": bool(self._linked()[1]), "reading": self._where(n) in self.reading,
             "checked": hm(last[0]) if last else "", "logs": bool(self.logs and self.logs[0] == name), "day": day,
             "stopped": bool(d) and d.get("active") not in (None, "active"), "reboot": d.get("reboot") == "yes",
             "reboot_wait": self._slots_count(n), "disk": "" if disk is None else f"{disk}% full", "disk_bad": (disk or 0) >= 85,
             "mem": d.get("mem") or "", "backup_db": bool(self.cfg.get("backup_db")), "auto_drop": bool(self.cfg["alerts"].get("auto_drop", True)),
             "never_signed": d.get("never_signed") == "yes"}
        if role == "relay":
            ok, total = watch.peers_split(d.get("peers"))
            days = watch.disk_forecast(self._rows(n))
            p.update(height=f"{h:,}" if isinstance(h, int) else "-", words=self._relay_words(d) if d else ("Reading the relay...", "mute"),
                     peers=f"{ok} of {total}" if total != "" else "", forecast="" if days is None else
                     f"Full in about {days} days" if days < 60 else f"Full in about {days // 30} months")
        else:
            checks = self._sign_checks(d, n) if d else {}
            checks["seat"] = (*self._seat_check(v, n), None)
            p["checks"] = [[k, self.CHECKS[k][checks.get(k, (None,))[0] is False], *checks.get(k, (None, "", None))] for k in self.CHECKS]
            p.update(hero=self._hero(v), block=self._forger_facts(d, n)["block"][:2],
                     blocks=self._days()["blocks"] if self.feed.snap.get("address") == n.get("address") else [])
        return p

    def _seat_check(self, v, n=None):
        rk = self.feed.snap.get("ranks", {}).get((n or {}).get("address"))
        if not v or v["state"] == "wait" or not (n or {}).get("address"):
            return None, "reading the round"
        return (False, "not among the seats of this round") if v["state"] == "noseat" else (True, f"rank {rk} of {v['seats']}" if rk else "")

    def _days(self):
        s = self.feed.snap
        if s.get("counts") is None:
            return {"text": "Not available right now" if s.get("history_error") or s.get("error") else "Reading...", "missed": 0, "rows": [], "blocks": []}
        now, rows = time.time(), []
        for (a, b, ms), made in zip(slots.by_day(s["missed"], now), s["counts"]):
            rows.append(["Today" if b > now else time.strftime("%a", time.localtime(a)), made, [hm(t) for t in ms]])
        return {"text": f"{len(s['missed'])} missed of {sum(s['counts']) + len(s['missed']):,}", "missed": len(s["missed"]), "rows": rows, "blocks": [
            [time.strftime("%H:%M:%S", time.localtime(t)), f"{r:,}", f"{h:,}", "Final" if h <= s.get("final", 0) else "Made"]
            for t, r, h in s["own"][:12]]}

    # ------------------------------------------------------------ tracked validators
    def api_track(self, who=None):
        if who is None:
            return self._confirm("Track a validator", "The validators of your forgers are here already. Add any other one.", "Track", "track", fields=[("who", "Name or address", "text")])
        try:
            self._track(who)
        except ValueError as e:
            raise Stop(str(e)) from None
        self.v_who = self._more()[-1]
        return {"go": "validator"}

    def api_untrack(self, address):
        self._untrack(address)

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
        self.checked = time.time()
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

    def api_add_node(self, host, port, user, role, relay="", password="", network=None):
        """A node that already runs. With a password the tool's key is installed first."""
        net.need(network)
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
            extra = {"network": network, **({"relay": relay, "link": "wireguard"} if role == "forger" else {})}
            n = watch.upsert_node(self.cfg, host, port, user, self.cfg["key"], role=role, **extra)
            ops.save_config(self.cfg)
            self._t_status((host, port, user))
            self.effects.append({"go": "node", "name": watch.node_name(n)})
        self.local.node = watch.node_name({"host": host, "port": port, "user": user})
        try:
            self._task("Connecting", t)
        finally:
            self.local.node = None

    def api_key_login(self, password=None):
        n = self._node()
        if password is None:
            return self._confirm("Set up key login", f"Enter the password of {n['user']} once. The app adds "
                                 "its key to the server and does not store the password.", "Add key", "key_login",
                                 fields=[("password", "Password", "secret")])

        def t():
            _path, pub, _new = ops.ensure_key(self.cfg["key"])
            ops.install_key_with_password(n["host"], n["port"], n["user"], password, pub)
            n["key"] = self.cfg["key"]
            ops.save_config(self.cfg)
            self.log(">> Key installed. From now on the tool logs in without a password.", "ok")
            self._t_status(self._where(n))
            return True, "Key login works", "The app logs in with its own key from now on."
        self._task("Setting up key login", t, done=lambda told: told)

    def api_remove(self, sure=False):
        n = self._node()
        if not sure:
            return self._confirm(f"Remove the {watch.role(n)}?", f"Remove this {watch.role(n)} from this {self.device}? Nothing changes on the server, and "
                                 "its history is kept.", "Remove", "remove", True, sure=True)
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
        rows, step, out = [r for r in self._rows(n) if r["ts"] >= now - span], span / 300, []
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
    def api_restart(self, sure=False, when="now"):
        n = self._node()
        role, v = watch.role(n), self._view_of(n)
        if not sure:
            title, text = f"Restart the {role}?", "It is offline for a few seconds."
            if not self._slots_count(n):
                return self._confirm(title, text, "Restart", "restart", sure=True)
            if slots.safe(v, slots.RESTART_NEEDS):
                why = ("Your validator has no slot this round" if v["state"] == "noseat" else
                       f"Your slot is {about(v['free'])} away" if v["state"] == "before" else
                       f"Your next slot is at least {about(v['free'])} away")
                return self._confirm(title, f"{text} {why}, so nothing is missed.", "Restart", "restart", sure=True)
            return self._or_wait(self._confirm(title, f"{text} Now it could miss your slot. {self._wait_words(v, slots.RESTART_NEEDS)}"
                                               "\n\nThe app can wait and restart it by itself.", "Restart", "restart", sure=True))

        def run():
            self._task(f"Restarting the {role}", self._t_restart_told, n, role, done=lambda told: told)
        if when == "safe":
            self._wait(n, f"Restart of the {role}", slots.RESTART_NEEDS, run)
        else:
            run()

    def _slots_count(self, n):
        """Can a restart of n miss a slot? Not when no forger uses it."""
        return watch.role(n) == "forger" or bool(self._linked_forger())

    @staticmethod
    def _or_wait(c):
        """The question c, answered with waiting for a safe moment; doing it now stays possible."""
        q = c["confirm"]
        now = q["ok"]
        q.update(ok="Wait for a safe moment", args={**q["args"], "when": "safe"},
                 other={"label": f"{now} now", "args": {**q["args"], "when": "now"}})
        return c

    def _t_restart_told(self, n, role):
        t0 = time.time()
        rc = self._t_restart(self._where(n), forger.FORGER_RESTART if role == "forger" else ops.RESTART, role)
        word, color, why = self._pill(n)
        if rc or color == "brick":
            return False, f"The {role} needs a look", why or f"The restart ended with an error, and the {role} shows: {word}."
        return True, f"{role.capitalize()} restarted", f"Running again after {max(1, round(time.time() - t0))} seconds. " + self._fine(n)

    def _fine(self, n):
        """One sentence on how a node does after a task."""
        name = watch.node_name(n)
        d = self._last(name)
        if watch.role(n) == "relay":
            return self._relay_words(d)[0] + "."
        good = [c[0] for c in self._sign_checks(d, n).values()]
        return "All signing checks pass." if all(x is True for x in good) else f"It shows: {self._pill(n)[0]}."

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

    def _run_pending(self):
        p = self.pending
        n = self._by_name(p["node"]) if p else None
        if p and not n:
            self.pending = None
            self._work()
        if not n or self.busy or not slots.safe(self._view_of(n), p["needs"]):
            return
        self.local.node = p["node"]
        try:
            try:    # log in before the moment is used
                self._ensure_node(self._where(n))
            except Exception as e:  # noqa: BLE001
                self.pending = None
                self._work()
                self._event(p["node"], "bad", f"{p['label']} was dropped", str(e))
                self._say_result(False, f"{p['label']} was dropped", str(e))
                return
            if slots.safe(self._view_of(n), p["needs"]) and self.pending is p:
                self.pending = None
                p["run"]()
                self._work()
        finally:
            self.local.node = None

    # ------------------------------------------------------------ upgrade
    def api_upgrade(self, sure=False, when=""):
        n = self._node()
        if not self._can_upgrade():
            self._task("Looking for a new release", self._t_check_upgrade, self._where(n), done=lambda _none: self._release_found())
            return None
        rel, (rn, fns), backup = self.latest, self._linked(), bool(self.cfg.get("backup_db"))
        tag = rel["tag"]
        if not sure:
            if fns:
                text = ("The relay and its forger are upgraded one after the other.\n\nThe forger stops first. The relay is upgraded "
                        "(signature check, " + ("database backup, " if backup else "") + "rollback if it fails) and has to be "
                        "synced again. Then the forger is upgraded and started. A node that is already up to date is left as it is.")
            else:
                text = (f"From {self.installed} to {tag}.\n\nThe app runs heartwood update: it checks the release "
                        "signature, " + ("backs up the database, " if backup else "") + "swaps the binary, waits for the relay's "
                        "sync and rolls back if the relay does not start.")
            text += "\n\nRead the release notes first. " + ("Keep the app open until it is done." if self.desktop else "The upgrade goes on when the phone's screen is off.")
            c = self._confirm(f"Upgrade to {tag}?", text, "Upgrade", "upgrade", sure=True, when="now")
            if fns and not slots.safe(self._view_of(n), slots.UPGRADE_NEEDS):
                c["confirm"]["text"] += ("\n\nYour slot could come while the forger is stopped. The app can wait until "
                                         "at least 4 minutes are free.")
                self._or_wait(c)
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

    def _release_found(self):
        """Says what came out of a look for a new heartwood release, with the next step on the button."""
        have, rel = self.installed or "unknown", self.latest
        if not rel:
            return False, "No release found", "GitHub shows no heartwood release for the testnet right now."
        if not self._can_upgrade():
            return True, "heartwood is up to date", f"{have} is the latest release."
        self._post({"title": f"heartwood {rel['tag']} is out", "text": f"You have {have}. Read the release notes before you upgrade.",
                    "ok": "Upgrade", "cancel": "Later", "call": "upgrade", "link": {"label": "Release notes", "url": rel["url"]}})
        return None

    def api_notes(self):
        if not self.latest:
            raise Stop("Look for a new release first.")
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
    def _script(self, label, script, status=False, good="", show=False, text=""):
        """Run a script on the open node. good: the title when it worked; it is not needed when its output is shown."""
        n = self._node()
        where = self._where(n)

        def t():
            rc = self._t_script(where, script)
            if status:
                self._t_status(where)
            return rc
        return self._task(label, t, show=show, done=lambda rc: None if show else (True, good, text or (self._fine(n) if status else "")) if rc == 0 else
                          (False, f"{label}: not done", "The password was wrong. Nothing was changed." if rc == 9 else
                           f"It ended with an error (exit {rc}). The log says why."))

    def api_health(self):
        return self._script("Health check", ops.HEALTH, show=True)

    def api_install_health(self):
        return self._task("Installing the health check", self._t_install_health, self._where(self._node()), show=True)

    def api_logs(self):
        n = self._node()
        if self.logs:
            old, self.logs = self.logs, None
            old[1].set()
            if old[0] == self.open_name:
                return
        stop = threading.Event()
        mine, here = (self.open_name, stop), self.open_name
        self.logs = mine
        self.log("\n== Live logs", "dim")

        def run():
            self.local.node = here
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
            raise Stop("No validator address in validators.json yet. Try again in a moment, or set the forger up with this app.")
        return addr

    def api_doctor(self):
        return self._script("Doctor", forger.FORGER_DOCTOR.format(addr=self._validator_of(self._node())), show=True)

    def api_blocks(self):
        n = self._node()
        try:
            rn = self._relay_of(n)
        except RuntimeError:
            rn = None
        return self._task("Blocks of the last 7 days", self._t_blocks, self._where(n), rn, self._validator_of(n), show=True)

    def api_fix(self, sure=False):
        addr = self._validator_of(self._node())
        if not sure:
            return self._confirm(
                "Fix first start", f"Reinstall the forger unit with --never-signed {addr}?\n\nOnly for a validator that has NEVER "
                "signed a block on this chain. heartwood checks it: the relay must be synced and show no block for the "
                "validator, or the forger refuses.\n\nIf it did sign before and the record was lost, do not use this: follow "
                "'Signed before and lost the record' in the docs.\n\nThe flag is removed again after the first block.",
                "Reinstall", "fix", True, sure=True)
        self._script("Fixing the first start", forger.reinstall_unit_script(addr), True, "First start fixed")

    def api_drop(self):
        self._script("Removing --never-signed", forger.DROP_NEVER_SIGNED, True, "--never-signed removed")

    def api_start_forger(self):
        self._script("Starting the forger", forger.FORGER_START, True, "Forger started")

    def api_update_ubuntu(self, password=None):
        n = self._node()
        if password is None:
            return self._confirm("Update Ubuntu", f"Ubuntu updates need sudo. Enter the password of {n['user']} (not stored).\n\n"
                                 "The update runs without prompts and keeps your existing config files.", "Update", "update_ubuntu",
                                 fields=[("password", "Password", "secret")])
        self._script("Updating Ubuntu", ops.with_password(ops.UPDATE_UBUNTU, password), True, "Ubuntu is up to date")

    def api_reboot(self, password=None, when="now"):
        n = self._node()
        role, v = watch.role(n), self._view_of(n)
        if password is None:
            count = self._slots_count(n)
            text = (f"The {role}'s whole server starts again. It is offline for about a minute, and the {role} starts by itself."
                    f"\n\nEnter the password of {n['user']} for sudo. It is not stored.")
            c = self._confirm("Restart the server?", text, "Restart server", "reboot", True, fields=[("password", "Password", "secret")])
            if count and not slots.safe(v, slots.UPGRADE_NEEDS):
                c["confirm"]["text"] = text + f"\n\nNow it could miss your slot. {self._wait_words(v, slots.UPGRADE_NEEDS)}"
                self._or_wait(c)["confirm"]["danger"] = False
            return c

        def run():
            self._task("Restarting the server", self._t_reboot, n, password, done=lambda told: told)
        if when == "safe":
            # a wrong password should be known now, not when the moment has come
            def try_it():
                if self._ensure_node(self._where(n)).run(ops.with_password(ops.sudo_script("true"), password))[0]:
                    return False, "Wrong password", "The server is not restarted."
                self._wait(n, "Restart of the server", slots.UPGRADE_NEEDS, run)
                return None
            self._task("Checking the password", try_it, done=lambda told: told)
        else:
            run()

    def _t_reboot(self, n, password, limit=300):
        """Restart the server and wait until the node answers from a new start of it."""
        where, role, boot = self._where(n), watch.role(n), "cat /proc/sys/kernel/random/boot_id"
        before, t0, rc = self._ensure_node(where).run(boot)[1].strip(), time.time(), 0
        try:
            rc = self._t_script(where, ops.with_password(ops.REBOOT, password))
        except Exception:  # noqa: BLE001  the connection drops during the restart
            pass
        if rc == 9:
            return False, "Wrong password", "The server is not restarted."
        self._drop(where)
        self.log("   waiting for the server...")
        d = {}
        while time.time() - t0 < limit:
            time.sleep(5)
            try:
                if self._ensure_node(where).run(boot, timeout=20)[1].strip() == before:
                    self._drop(where)
                    continue
                d = self._t_status(where)
            except Exception:  # noqa: BLE001  not back yet
                self._drop(where)
                continue
            if d.get("active") == "active" and not d.get("starting"):
                sec = round(time.time() - t0)
                self._event(watch.node_name(n), "ok", f"{role.capitalize()} server restarted")
                return True, "Server restarted", f"The {role} runs again after {sec} seconds. " + self._fine(n)
        self._event(watch.node_name(n), "bad", f"{role.capitalize()} server restart: no answer")
        return False, "The server is back, but not its node" if d else "The server does not answer yet", \
            f"{limit // 60} minutes have passed. Look at it in your provider's web console."

    # ------------------------------------------------------------ voter rewards
    def api_payout_refresh(self):
        """Read the relay, and the wallet and the declaration from the chain, which the relay itself does every 5 minutes."""
        n = self._pay_relay() if self.v_who else None
        if not n or self.pay_reading:
            return
        self.pay_reading = True

        def go():
            try:
                self._read_status(watch.node_name(n))
                self._payout_look(n)
            except Exception as e:  # noqa: BLE001
                self.log(f"!! The wallet could not be read: {e}", "bad")
                self._say_result(False, "Wallet not read", f"The IceRoot API did not answer, so the figures are the relay's own. {e}")
            finally:
                self.pay_reading = False
        self._thread(go)

    def api_payout_history(self, look=False):
        """What each voter got. look: read new payments from the chain too, which goes on after this answer."""
        n = self._pay_relay() if self.v_who else None
        s = self._payout_state(n)
        if not s:
            raise Stop("Voter rewards are not set up on this relay.")
        h = self.pay_history
        if not h or h.wallet != s["wallet"]:
            h = self.pay_history = History(s["wallet"], ops.app_dir() / "payouts.json")
        if look and not self.pay_looking:
            self.pay_looking, self.pay_error = True, ""

            def go():
                try:
                    h.read(time.time())
                except Exception as e:  # noqa: BLE001
                    self.pay_error = f"The payments could not be read: {e}"
                finally:
                    self.pay_looking = False
            self._thread(go)
        all_ = self.seats.snap.get("all") or {}
        return {**payout_history(h, s, time.time(), lambda a: (all_.get(a) or {}).get("name") or ""), "wallet": h.wallet, "reading": self.pay_looking,
                "error": "", "problem": self.pay_error, "explorer": valid.explorer("", "ADDRESS")}

    def api_payout_preview(self, share=None):
        n = self._pay_node()
        if share is None:
            title, text, fields = self._payout_share_form(n)
            return self._confirm(title, text, "Preview", "payout_preview", fields=fields)
        return self._task("Previewing a payout", self._t_payout_preview, self._where(n), *self._payout_share(n, {"share": share}), show=True)

    def api_payout_settings(self, **form):
        n = self._pay_node()
        if not form:
            title, text, fields = self._payout_form(n)
            return self._confirm(title, text, "Save", "payout_settings", fields=fields)
        conf, phrase, password = self._payout_conf(n, form)
        new = not self._payout_state(n)
        self._task("Setting up voter rewards" if new else "Saving", self._t_payout_apply, self._where(n), password, conf, phrase,
                   done=lambda _none: None if new else (True, "Saved on the relay", "It works with these settings from now on."))

    def api_payout_phrase(self, password=None):
        n = self._pay_node()
        if password is None:
            return self._confirm("Recovery phrase", f"Shows the recovery phrase of the payout wallet. Enter the password of {n['user']} on "
                                 "the relay (not stored).", "Show", "payout_phrase", fields=[("password", "Password", "secret")])
        self._task("Opening the payout wallet", self._t_payout_phrase, self._where(n), password)

    def _payout_done(self, address, phrase):
        self._tell("Payout wallet", PHRASE_TEXT.format(address=address, phrase=phrase) if phrase else
                   f"The payout wallet is ready. Send {UNIT} to this address to fund the payouts:\n\n{address}")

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
        self._script("Resetting database", ops.RESET_DB, True, "Database reset", "The relay reads the whole chain again. That takes a while.")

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
            return self._confirm(f"Password of {n['user']}", f"Changes the login and sudo password of {n['user']} on this server. "
                                 f"At least {forger.MIN_USER_PASSWORD} characters. Save it in your password manager. The tool "
                                 "does not store it.", "Change", "user_password",
                                 fields=[("current", "Current password", "secret"), ("new", "New password", "secret"),
                                         ("again", "Repeat new password", "secret")])
        self._new_secret(new, again, forger.MIN_USER_PASSWORD)
        self._script(f"Changing the password of {n['user']}", ops.with_password(forger.user_password_script(n["user"], new), current),
                     good="Password changed", text="Save the new one in your password manager.")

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
            hosts = (["forger: the consensus key and ~/heartwood-forger.pass"] if fn else []) + \
                (["relay: the registered node key and ~/heartwood-node.pass (skipped if the relay still uses the "
                  "tool's own node key)"] if rn else [])
            return self._confirm("Change key passphrase", "Seals the validator key files under one new passphrase:\n\n- "
                                 + "\n- ".join(hosts) + "\n\nThe keys stay the same; nothing restarts. The wallet's own copies on "
                                 "your PC keep the old passphrase: keep both passphrases with those files.\n\n"
                                 f"At least {forger.MIN_KEY_PASSPHRASE} characters. The tool does not store it.", "Change",
                                 "key_passphrase", fields=[("new", "New passphrase", "secret"),
                                                           ("again", "Repeat new passphrase", "secret")])
        self._new_secret(new, again, forger.MIN_KEY_PASSPHRASE)

        def told(_none):
            good = not any(t.startswith("!! Stopped") for t, _c in self._out(self._here()).lines[-6:])
            return (True, "Key passphrase changed", "Save the new passphrase in your password manager.") if good else \
                (False, "Key passphrase: not done", "It stopped on the way. The log says where.")
        self._task("Changing the key passphrase", self._t_key_passphrase, self._where(n), fn, rn, new, done=told)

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
        return {"id": self.ask_no, "title": f"{self._title(self.open_name)} terminal"}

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
    PLAIN = ("host", "port", "admin", "adminkey", "user", "harden", "link", "f_relay", "f_address", "f_ckey", "f_nkey", "network")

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
        self.form, self.secrets = {"port": "22", "admin": "root", "link": "wireguard", "harden": False, "network": net.TESTNET.key}, {}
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
                "relays": [[watch.node_name(n), self._title(watch.node_name(n))] for n in self.cfg["nodes"] if watch.role(n) == "relay"], "steps": self.steps,
                "running": self.setup_running, "failed": self.setup_failed, "done": done, "note": self.setup_note,
                "node_id": res.get("node_id") or "", "stopping": bool(self.setup_stop and self.setup_stop.is_set())}

    def api_setup_form(self, fields):
        """What was typed. Secrets are kept sealed by the system's key store."""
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
        except Exception as e:      # on Android any Java exception
            raise OSError(f"the key store: {e}") from e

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
        """A file that was chosen; path is a private copy of it. Key files keep their names."""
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
        net.need(f.get("network"))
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
                    raise Stop(f"Choose the key file again: the copy on this {self.device} is gone.")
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
            extra = {"role": self.setup_role, "network": self.form.get("network")}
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
            self.setup_note = "Fix the cause shown below, then continue."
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
        own = self._own()
        if self.v_who not in own:
            self.v_who = own[0] if own else ""
        who, all_, now = self.v_who, self.seats.snap.get("all") or {}, time.time()
        short = lambda a: (all_.get(a) or {}).get("name") or f"{a[:9]}...{a[-4:]}"  # noqa: E731
        p = {"who": who, "names": [[a, short(a)] for a in own], "pay": None}
        if not who:
            return p
        mine = self.feed.snap.get("address") == who
        sums = self.feed.snap.get("earned") if mine else ((self.seats.snap.get("own") or {}).get(who) or {}).get("earned")
        rank, day = self.feed.snap.get("ranks", {}).get(who), None
        if rank:
            day = rewards.per_day(*self.feed.snap.get("reward") or (None, 0), rank, ((self.seats.snap.get("own") or {}).get(who) or {}).get("filled"))
        p.update(card=seats.card(who, self.feed.snap, self.seats.snap, now), days=self._days() if mine else None, tracked=who in self._more(),
                 earned={k: [rewards.text(x), x[1]] for k, x in sums.items()} if sums else None,
                 day="" if day is None else rewards.text((day, 0, False)))
        rn = self._pay_relay()
        if rn:
            at, d = self.node_last.get(watch.node_name(rn)) or (0, None)
            p["pay"] = {**self._payout_view(rn), "reading": self.pay_reading or self._where(rn) in self.reading,
                        "checked": hm(at) if at else "", "down": bool(at) and d is None}
        return p

    def _pay_relay(self):
        """The relay that pays the voters of the validator on the screen. None for a validator that is only tracked."""
        fn = next((n for n in self.cfg["nodes"] if watch.role(n) == "forger" and n.get("address") == self.v_who), None)
        try:
            return self._relay_of(fn) if fn else None if self.v_who != self.cfg["validator"].get("address") else self._v_relay()
        except RuntimeError:
            return None

    def _pay_node(self):
        rn = self._pay_relay() if self.v_who else None
        rn = rn or (self._current_node() if self.role() == "relay" else None)
        if not rn:
            raise Stop("Voter rewards are paid by a relay. Add the relay of this validator first.")
        self.open_name = watch.node_name(rn)     # its log is the one to show
        return rn

    def _guide_page(self):
        va = self.cfg["validator"]
        if not va.get("address"):
            va["address"] = next((n["address"] for n in self.cfg["nodes"] if n.get("address")), "")
        n = self._v_relay()
        return {"clock": valid.clock_text(time.time()), "relays": [[watch.node_name(x), self._title(watch.node_name(x))] for x in self.cfg["nodes"]
                                                                   if watch.role(x) == "relay"],
                "node": watch.node_name(n) if n else "", "form": {"name": va.get("name") or "", "p2p": va.get("p2p") or "", "address": va.get("address") or ""},
                "steps": [[k, t, bool(va["checks"].get(k))] for k, t in valid.STEPS],
                "views": valid.VIEWS, "links": [t for t, _u in valid.LINKS]}

    def _v_watch_line(self):
        va, al = self.cfg["validator"], self.cfg["alerts"]
        on = bool(al.get("validator"))
        return self.v_line if on and self.v_line else (
            "When it registers, gains or loses its seat, moves 5 or more ranks, changes status, or its forger stops attesting." if not on else
            "Fill in the validator's address or name in the guide on the Validator page." if not (va.get("address") or va.get("name"))
            else f"Checked with the relay every {al.get('interval', 5)} min.")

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
            proof, nid = valid.sync_proof(n, node, int(self.cfg["validator"].get("p2p") or 17668), self.vout.add, f"this {self.device}")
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
        return {"alerts": {k: al.get(k) for k in ("enabled", "interval", "behind", "disk", "release", "disk_pct")} | {
                    "tray": al.get("tray", True), "autostart": bool(al.get("autostart"))},
                "validator": bool(al.get("validator")), "v_line": self._v_watch_line(), "behind_blocks": watch.BEHIND_BLOCKS, "countdown": bool(self.cfg.get("countdown")), "theme": self.cfg["theme"],
                "key": pub.read_text().strip() if pub.exists() else "",
                "nodes": [[watch.node_name(n), self._title(watch.node_name(n)), bool(n.get("watch"))] for n in self.cfg["nodes"]],
                "more": [[a, (self.seats.snap.get("all") or {}).get(a, {}).get("name") or a] for a in self._more()]}

    def api_alerts(self, **values):
        al = self.cfg["alerts"]
        for k, v in values.items():
            if k == "interval":
                al[k] = min(60, max(2 if self.desktop else 5, int(v)))
            elif k in ("enabled", "behind", "disk", "release"):
                al[k] = bool(v)
            elif k == "tray" and self.desktop:
                al[k] = bool(v)
            elif k == "autostart" and self.desktop:
                self.host.autostart(bool(v))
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
        blob = sync.pack(sync.collect(self.cfg, f"the {'Windows' if self.desktop else 'Android'} app {self.version}", keys), password)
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
        if self.store:
            return
        try:
            rel = upd.latest()
        except Exception as e:  # noqa: BLE001  offline or no release
            if manual:
                self.update_text = f"Could not reach GitHub: {e}"
            return
        self.site = upd.site(rel["url"])
        if rel["version"] and upd.is_newer(rel["version"], self.version) and (self.desktop or upd.APK in rel["assets"]):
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
        if self.desktop and not self.host.can_install():
            return {"open": self.site + "tool/"}       # the portable and the Python version are replaced by hand

        def prog(got, total):
            self.update_text = f"Downloading version {rel['version']}... " + (f"{got * 100 // total}%" if total else f"{got // 1048576} MB")

        def run():
            try:
                tempfile.tempdir = str(self._temp("x").parent)
                got = upd.fetch_installer(rel, prog, name=upd.SETUP if self.desktop else upd.APK)
                if self.desktop:
                    self.update_text = "Checksum OK. Installing. The app opens again in a moment."
                    self.host.install(str(got))
                    return
                self.update_text = "Checksum OK. Android asks you to install it."
                self.effects.append({"install": str(got)})
            except Exception as e:  # noqa: BLE001
                self.update_text = f"Update failed: {e}"
            finally:
                tempfile.tempdir = None
        self._thread(run)
