"""IceRoot Node Tool - start screen, relay page, forger page and mini window.

Mixed into App (iceroot_node_tool.pyw), which owns the connection, the tasks and the settings.
"""
import math
import sys
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

import node_forger as forger
import node_ops as ops
import node_payout_setup as payouts
import node_seats as seats
import node_slots as slots
import node_watch as watch
from node_flows import hm
from node_net import UNIT
from node_theme import C, FONT, MONO

try:  # smooth ring; without pillow it is drawn on the canvas
    from PIL import Image, ImageDraw, ImageTk
except Exception:  # noqa: BLE001
    Image = None

RANGES = (("24 hours", 86400), ("7 days", 7 * 86400), ("30 days", 30 * 86400))
CELL = {"made": ("made", "made"), "now": ("final", "final"), "missed": (None, "miss"), "late": (None, "slot"),
        "todo": (None, "todo")}


def label(parent, text="", size=10, bold=False, color="ink", bg=None, **kw):
    kw.setdefault("anchor", "w")
    kw.setdefault("justify", "left")
    return tk.Label(parent, text=text, font=(FONT[0], size, "bold" if bold else "normal"), fg=C[color],
                    bg=bg or parent.cget("bg"), bd=0, padx=0, pady=0, **kw)


def put(w, text, color=None):
    """Change a label only when needed (called every second)."""
    if w.cget("text") != text:
        w.config(text=text)
    if color and w.cget("fg") != C[color]:
        w.config(fg=C[color])


def wrap_to_width(lab, minus=0):
    def fit(e):
        w = max(120, e.width - minus)
        if int(str(lab.cget("wraplength"))) != w:  # setting it again would send the next <Configure>
            lab.config(wraplength=w)
    lab.bind("<Configure>", fit, add="+")
    return lab


class Scroll(tk.Frame):
    """A page that scrolls when the window is too low for it. Put widgets into .body."""

    def __init__(self, parent):
        super().__init__(parent, bg=C["bg"])
        self.cv = tk.Canvas(self, bg=C["bg"], highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, command=self.cv.yview)
        self.cv.configure(yscrollcommand=self._bar)
        # the scrollbar has its own column: a page that got wider or narrower with it could flicker for ever
        self.columnconfigure(0, weight=1)
        self.columnconfigure(1, minsize=self.sb.winfo_reqwidth())
        self.rowconfigure(0, weight=1)
        self.cv.grid(row=0, column=0, sticky="nsew")
        self.body = tk.Frame(self.cv, bg=C["bg"])
        self.win = self.cv.create_window(0, 0, window=self.body, anchor="nw", width=1000)  # a width of its own, always:
        # without one the page follows its texts, whose line breaks follow the page
        self.body.bind("<Configure>", lambda _e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self.win, width=e.width))
        self.shown = False

    def pad(self, side):
        """Side margins of the page: the scrollbar's column is part of the right one."""
        return side, max(0, side - self.sb.winfo_reqwidth())

    def _bar(self, a, b):
        need = float(a) > 0 or float(b) < 1
        if need != self.shown:
            self.shown = need
            if need:
                self.sb.grid(row=0, column=1, sticky="ns")
            else:
                self.sb.grid_remove()
        self.sb.set(a, b)

    def wheel(self, steps):
        if self.shown:
            self.cv.yview_scroll(steps, "units")


class Strip(tk.Canvas):
    """The running round as 53 cells; your slot stands out."""

    def __init__(self, parent, height, gap=2):
        super().__init__(parent, height=height, bg=parent.cget("bg"), highlightthickness=0, bd=0, width=100)
        self.h, self.gap, self.key = height, gap, None
        self.view = None
        self.bind("<Configure>", lambda _e: self.draw(self.view, True))

    def draw(self, v, force=False):
        self.view = v
        mines = v.get("mines", [v["mine"]]) if v else ()     # several validators can have a slot
        key = (v["round"], tuple(mines), tuple(v["cells"])) if v else None
        if key == self.key and not force:
            return
        self.key = key
        self.delete("all")
        w = self.winfo_width()
        cells = v["cells"] if v else ["todo"] * 53
        n = len(cells)
        low = round(self.h * .68)
        for i, st in enumerate(cells):
            x0, x1 = round(i * w / n), round((i + 1) * w / n) - self.gap
            mine = i + 1 in mines
            fill, line = CELL[st]
            if mine and st in ("todo", "now", "late"):
                fill = line = "slot"
            elif mine:
                line = "slot"
            self.create_rectangle(x0, self.h - (self.h if mine else low), max(x1, x0 + 1), self.h - 1,
                                  fill=C[fill] if fill else self.cget("bg"), outline=C[line])


class Ring(tk.Canvas):
    """The running round as a ring, with the countdown in the middle."""

    def __init__(self, parent, size):
        super().__init__(parent, width=size, height=size, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        self.size, self.key, self.img = size, None, None
        c = size / 2
        self.t = [self.create_text(c, c + dy * size, text="", font=(FONT[0], fs, b), justify="center")
                  for dy, fs, b in ((-.135, 11, "normal"), (0, 40, "bold"), (.135, 11, "normal"))]

    def draw(self, v, texts, color, force=False):
        for item, text, col in zip(self.t, texts, ("mute", color, "mute")):
            if self.itemcget(item, "text") != text:
                self.itemconfigure(item, text=text)
            self.itemconfigure(item, fill=C[col])
        big = 40 if len(texts[1]) <= 5 else 24
        self.itemconfigure(self.t[1], font=(FONT[0], big, "bold"))
        key = (v["round"], v["mine"], tuple(v["cells"]), C["bg"]) if v else C["bg"]
        if key == self.key and not force:
            return
        self.key = key
        self.delete("ring")
        cells = v["cells"] if v else ["todo"] * 53
        segs = []
        for i, st in enumerate(cells):
            mine = v and v["mine"] == i + 1
            fill, line = {"made": ("made", None), "now": ("final", None), "missed": (None, "miss"),
                          "late": (None, "slot"), "todo": ("ring", None)}[st]
            if mine and st in ("todo", "now", "late"):
                fill, line = "slot", None
            elif mine:
                line = "slot"
            segs.append((i, fill, line, bool(mine)))
        k = 4 if Image else 1
        im = Image.new("RGB", (self.size * k,) * 2, C["bg"]) if Image else None
        d = ImageDraw.Draw(im) if Image else None
        c, n = self.size * k / 2, len(cells)
        for i, fill, line, mine in segs:
            a0, a1 = ((i + g) / n * 2 * math.pi - math.pi / 2 for g in (.09, .91))
            r1, r0 = c * (.99 if mine else .92), c * .74
            pts = []
            for r, order in ((r1, range(5)), (r0, range(4, -1, -1))):
                pts += [(c + r * math.cos(a0 + (a1 - a0) * s / 4), c + r * math.sin(a0 + (a1 - a0) * s / 4)) for s in order]
            if d:
                if fill:
                    d.polygon(pts, fill=C[fill])
                if line:
                    d.line(pts + pts[:2], fill=C[line], width=round(1.6 * k), joint="curve")
            else:
                self.create_polygon(*[x for p in pts for x in p], fill=C[fill] if fill else "", tags="ring",
                                    outline=C[line] if line else "")
        if im:
            self.img = ImageTk.PhotoImage(im.resize((self.size, self.size), Image.LANCZOS), master=self)
            self.create_image(0, 0, image=self.img, anchor="nw", tags="ring")
        self.tag_lower("ring")


class Screens:
    """Screens of the App that show nodes."""

    # ------------------------------------------------------------ shared pieces
    def px(self, n):
        """Pixels at this display's scaling (Tk scales fonts by itself, but not lengths)."""
        return round(n * self.winfo_fpixels("1i") / 96)

    def _link(self, parent, text, cmd, size=10, bold=False):
        lab = label(parent, text, size, bold, "link", cursor="hand2")
        lab.config(font=(FONT[0], size, "bold underline" if bold else "underline"))
        lab.bind("<Button-1>", lambda _e: cmd())
        return lab

    def _menu(self, button, entries):
        """Open a menu under a button. entries: (text, command or tk variable, enabled) or None for a line."""
        m = tk.Menu(self, tearoff=0, bg=C["panel"], fg=C["ink"], activebackground=C["press"],
                    activeforeground=C["ink"], disabledforeground=C["dis_fg"], font=(FONT[0], 10), bd=0)
        for e in entries:
            if e is None:
                m.add_separator()
            elif isinstance(e[1], tk.BooleanVar):
                m.add_checkbutton(label=e[0], variable=e[1], command=e[2], selectcolor=C["ink"])
            else:
                m.add_command(label=e[0], command=e[1], state="normal" if e[2] else "disabled")
        self._open_menu = m  # keeps it alive while it is open
        m.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())

    def _facts(self, parent, keys, minsize=130):
        """A row of small headings with a value and a line under it: {key: (value label, line label)}."""
        out = {}
        bg = parent.cget("bg")
        for i, (k, head) in enumerate(keys):
            parent.columnconfigure(i, weight=1, uniform="f", minsize=self.px(minsize))
            f = tk.Frame(parent, bg=bg)
            f.grid(row=0, column=i, sticky="nsew", padx=(0, self.px(12)))
            label(f, head, 10, color="mute").pack(anchor="w")
            v = label(f, "-", 17, True)
            v.pack(anchor="w")
            s = wrap_to_width(label(f, "", 10, color="mute"))
            s.pack(fill="x")
            out[k] = (v, s)
        return out

    def _wheel(self, e):
        w = self.winfo_containing(e.x_root, e.y_root)
        if w is None or w is self.out or w.winfo_toplevel() is not self:
            return
        page = {"home": self.home_scroll, "monitor": self.page_scroll}.get(self.cur_screen)
        if page:
            page.wheel(-1 if getattr(e, "num", 0) == 4 or e.delta > 0 else 1)

    # ------------------------------------------------------------ slot data
    def _my_forger(self):
        """The forger whose slot is shown: the open forger page's node, else the first saved one."""
        n = self._current_node() if self.cur_screen == "monitor" else None
        if n and watch.role(n) == "relay":
            n = self._linked_forger()
        if n and watch.role(n) == "forger":
            return n
        return next((x for x in self.cfg["nodes"] if watch.role(x) == "forger"), None)

    def _my_address(self):
        n = self._my_forger()
        # a tracked validator only without any forger: for a forger it would give the wrong moment for a restart
        return (n or {}).get("address") or (self.cfg.get("validator") or {}).get("address") or \
            ("" if n else next(iter(self._more()), ""))

    def _slot_view(self):
        s = self.feed.snap
        return slots.view(s, time.time()) if s.get("address") == self.feed_addr else None

    def _smooth(self, change, *a):
        """Run a change of the whole window; on Windows behind a picture of the old view (node_curtain)."""
        if self.curtain_up or not self.curtain.up():
            change(*a)
            return
        self.curtain_up = True
        try:
            change(*a)
            self.update_idletasks()
            end = time.monotonic() + .15
            while time.monotonic() < end and self.tk.dooneevent(4 | 2):    # TCL_WINDOW_EVENTS, TCL_DONT_WAIT: paint now
                pass
            self.update_idletasks()
        finally:
            self.curtain.down()
            self.curtain_up = False

    def _tick(self):
        """Once a second: countdowns on the visible screen, and a restart that waits for its moment."""
        try:
            shown = self.state() in ("normal", "zoomed")
            addr = self._my_address()
            if addr != self.feed_addr:
                self.feed_addr = addr
                self.feed.wake.set()
            self._look_own()
            on = bool(self.mini or self.pending or shown)
            if on and not self.feed_on:
                self.feed.wake.set()
                self.seats.wake.set()
            self.feed_on = on
            v = self._slot_view()
            if shown and self.cur_screen == "home":
                self._home_slot(v)
            elif shown and self.cur_screen == "monitor":
                self._page_slot(v)
            if self.mini:
                self._mini_draw(v)
            self._run_pending(v)
        finally:
            self.after(1000, self._tick)

    def _feed_changed(self):
        """New answer from the public API."""
        s = self.feed.snap
        key = (s.get("address"), tuple(s.get("own") or ()), tuple(s.get("missed") or ()), bool(s.get("history_error")),
               str(s.get("earned")), s.get("filled"), s.get("ranks", {}).get(s.get("address")))
        if key != self.feed_key:
            self.feed_key = key
            self._home_events()
            self._show_days()
            self._show_earned()
            self._render_deployed()

    def _seats_changed(self):
        """New answer about your validators: rank, votes, record."""
        if self.cur_screen == "home":
            self._render_own()

    # ------------------------------------------------------------ start screen
    def _build_home(self, H):
        self.home_scroll = sc = Scroll(H)
        sc.pack(fill="both", expand=True)
        B = tk.Frame(sc.body, bg=C["bg"], pady=self.px(20))
        B.pack(fill="both", expand=True, padx=sc.pad(self.px(32)))
        top = tk.Frame(B, bg=C["bg"])
        top.pack(fill="x")
        label(top, "IceRoot Node Tool", 20, True).pack(side="left")
        self.l_overall = label(top, "", 11, color="mute")
        self.b_new = ttk.Button(top, text="Set up a node", command=lambda: self._menu(self.b_new, (
            ("Relay on a new server", lambda: self.open_setup("relay"), True),
            ("Forger on a second server", lambda: self.open_setup("forger"), True), None,
            ("Add a node that already runs", lambda: self.open_node(None), True))))
        self.b_new.pack(side="right")
        ttk.Button(top, text="Mini window", command=self.toggle_mini).pack(side="right", padx=self.px(8))
        self.b_sync = ttk.Button(top, text="Export / import", command=lambda: self._menu(self.b_sync, (
            ("Export settings...", lambda: self.export_settings(True), True),
            ("Export settings without SSH keys...", lambda: self.export_settings(False), True), None,
            ("Import settings...", self.import_settings, True))))
        self.b_sync.pack(side="right")
        ttk.Button(top, text="Alerts", width=-7, command=self.open_alerts).pack(side="right", padx=(0, self.px(8)))
        ttk.Button(top, text="Validator", width=-7, command=lambda: self.show("validator")).pack(side="right", padx=self.px(8))
        ttk.Button(top, text="Slotwatch", width=-7, command=self.open_slotwatch).pack(side="right")
        self.l_overall.pack(side="left", padx=self.px(16), pady=(self.px(6), 0))     # last: it gives way, not a button

        # first use: two tiles instead of the round and the nodes
        self.home_first = f = tk.Frame(B, bg=C["bg"])
        label(f, "Set up and look after a heartwood testnet relay and forger, each on its own VPS.", 11,
              color="mute").pack(anchor="w", pady=(self.px(18), self.px(14)))
        row = tk.Frame(f, bg=C["bg"])
        row.pack(fill="x")
        for i, (title, text, go, cmd) in enumerate((
                ("Set up a relay", "A fresh Ubuntu 24.04 VPS becomes a running, verified relay: updates, user, firewall, "
                 "signed download, node key, service and health check. About 10 minutes.", "Set up relay",
                 lambda: self.open_setup("relay")),
                ("Set up a forger", "A second VPS that holds the consensus key: private link to your relay, wallet key "
                 "files copied for you, first block handled. Needs a relay first.", "Set up forger",
                 lambda: self.open_setup("forger")))):
            row.columnconfigure(i, weight=1, uniform="t")
            t = tk.Frame(row, bg=C["panel"], padx=self.px(24), pady=self.px(20))
            t.grid(row=0, column=i, sticky="nsew", padx=(0, self.px(16)) if i == 0 else 0)
            label(t, title, 16, True).pack(anchor="w")
            wrap_to_width(label(t, text, 11, color="mute")).pack(fill="x", pady=(self.px(6), self.px(16)))
            ttk.Button(t, text=go, style="Accent.TButton", command=cmd).pack(anchor="w")
        self._link(f, "Add a node that already runs", lambda: self.open_node(None), 11).pack(anchor="w", pady=(self.px(16), 0))
        self._link(f, "Track a validator without a node", self.track_validator, 11).pack(anchor="w", pady=(self.px(6), 0))
        self._link(f, "Import settings from another PC or the Android app", self.import_settings, 11).pack(anchor="w", pady=(self.px(6), 0))

        self.home_main = m = tk.Frame(B, bg=C["bg"])
        hero = tk.Frame(m, bg=C["bg"])
        hero.pack(fill="x", pady=(self.px(20), self.px(8)))
        self.h_words = [label(hero, "", 32, True), label(hero, "", 32, True, "slot"), label(hero, "", 11, color="mute")]
        self.h_words[0].pack(side="left")
        self.h_words[1].pack(side="left", padx=(self.px(10), 0))
        self.h_words[2].pack(side="left", padx=self.px(20), pady=(self.px(16), 0))
        self.h_strip = Strip(m, self.px(42))
        self.h_strip.pack(fill="x")
        leg = tk.Frame(m, bg=C["bg"])
        leg.pack(fill="x", pady=(self.px(8), 0))
        for text, fill, line in (("Block made", "made", "made"), ("Forging now", "final", "final"),
                                 ("Your slot", "slot", "slot"), ("Missed", "bg", "miss"), ("Still to come", "bg", "todo")):
            tk.Frame(leg, bg=C[fill], width=self.px(12), height=self.px(12), highlightthickness=1,
                     highlightbackground=C[line]).pack(side="left", padx=(0, self.px(6)))
            label(leg, text, 10, color="mute").pack(side="left", padx=(0, self.px(18)))
        self.h_own = tk.Frame(m, bg=C["bg"])
        self.h_own.pack(fill="x", pady=(self.px(20), 0))
        self.own_key = None
        self._link(m, "Track another validator", self.track_validator, 10).pack(anchor="w")
        self.deployed = tk.Frame(m, bg=C["bg"])
        self.deployed.pack(fill="x", pady=(self.px(20), 0))
        label(m, "What happened", 13, True).pack(anchor="w", pady=(self.px(18), self.px(4)))
        self.h_events = tk.Frame(m, bg=C["bg"])
        self.h_events.pack(fill="x")

        end = tk.Frame(B, bg=C["bg"])
        end.pack(side="bottom", fill="x", pady=(self.px(18), 0))
        uf = tk.Frame(end, bg=C["bg"])
        uf.pack(anchor="w")
        self.l_update = ttk.Label(uf, text=f"IceRoot Node Tool {self.VERSION}", foreground=C["mute"])
        self.l_update.pack(side="left")
        self.b_update = ttk.Button(uf, text="Update now", style="Accent.TButton", command=self.update_tool)
        self.l_badge = tk.Label(uf, text=" NEW ", bg=C["brick"], fg=C["onaccent"], font=(FONT[0], 8, "bold"))
        self.l_check = self._link(uf, "Check for updates", lambda: self._start_update_check(True), 9)
        self.l_check.pack(side="left", padx=(14, 0))
        self.tool_rel = None
        if "--updated" in sys.argv:
            self.l_update.config(text=f"Updated to IceRoot Node Tool {self.VERSION}.", foreground=C["ok"])
            if not getattr(self, "_shown_whats_new", False):
                self._shown_whats_new = True
                self.after(600, self.whats_new)
        links = tk.Frame(end, bg=C["bg"])
        links.pack(anchor="w", pady=(self.px(6), 0))
        for text, url in (("Official testnet node guide", "https://docs.iceroot.com/network/run-a-testnet-node/"),
                          ("Web guide", "https://zuizzi.github.io/iceroot-node-guide/"),
                          ("Tool page and updates", "https://zuizzi.github.io/iceroot-node-guide/tool/")):
            self._link(links, text, lambda u=url: webbrowser.open(u), 9).pack(side="left", padx=(0, 18))
        self._render_deployed()

    def _home_slot(self, v):
        v, name = self._next_view(v)
        a, b, col, line = self._slot_words(v)
        if name:
            line = f"{name}: {line}"
        self._render_own()
        put(self.h_words[0], a, "miss" if col == "miss" else "ink")
        put(self.h_words[1], b, "slot")
        put(self.h_words[2], line)
        self.h_strip.draw(v)

    def _render_deployed(self):
        """Panels for the saved nodes on the start screen."""
        box = getattr(self, "deployed", None)
        if box is None or not box.winfo_exists():
            return
        nodes = sorted(self.cfg["nodes"], key=lambda n: (watch.role(n) != "relay", watch.node_name(n)))
        show, hide = (self.home_main, self.home_first) if nodes or self._own() else (self.home_first, self.home_main)
        if hide.winfo_manager() or not show.winfo_manager():
            hide.pack_forget()
            show.pack(fill="both", expand=True)
        states = [self._node_state(n) for n in nodes]
        bad = [s for s in states if s[1] == "brick"]
        text = ("" if not nodes else f"{len(bad)} of {len(nodes)} nodes need a look." if bad else
                "Checking your nodes..." if any(s[0] in ("Not checked yet", "Checking...") for s in states) else "Everything is running."
                if all(s[1] == "ok" for s in states) else "")
        put(self.l_overall, text, "brick" if bad else "mute")
        own = self._own()
        key = [(watch.node_name(n), watch.role(n), n.get("address") in own) for n in nodes]
        if key != self.cards_key:
            self.cards_key = key
            self._build_cards(box, key)
        for n, (word, col, why), (l_word, f, bar, l_note) in zip(nodes, states, self.cards):
            name = watch.node_name(n)
            ts, d = self.node_last.get(name, (None, None))
            d = (self.node_old.get(name) if ts is None else d) or {}
            put(l_word, word, col)
            if watch.role(n) == "relay":
                self._fill(f, self._relay_facts(d))
            else:
                self._fill(f, self._forger_facts(d, n))     # what its validator's panel shows has no label here
            bar.rows = rows = watch.load(n, time.time() - 86400)
            now = (len(rows), rows[-1]["ts"] if rows else 0, C["bg"])
            if now != bar.key:
                bar.key = now
                self._uptime_bar(bar, rows, 86400)
            if why:
                note, ncol = why, "brick"
            elif len(rows) > 1:
                sm = watch.summary(rows)
                note, ncol = f"Up in {sm['uptime']:.1f}% of {sm['checks']} checks in the last 24 hours", "mute"
            elif self.cfg["alerts"].get("enabled") and n.get("watch"):
                note, ncol = "The first checks are running", "mute"
            else:
                note, ncol = "Turn on Alerts to record uptime", "mute"
            put(l_note, note, ncol)
        self._home_events()

    OWN = (("rank", "Rank"), ("margin", "Votes ahead"), ("slot", "Slot this round"), ("missed", "Missed"),
           ("filled", "Slots filled"), ("earned", f"{UNIT} today"))

    def _render_own(self):
        """Panels of your validators; called every second, so it changes only what is new."""
        own = self._own()
        key = own, tuple(self._more())
        if key != self.own_key:
            self.own_key = key
            self._build_own(own)
        now = time.time()
        for a, (l_name, l_word, heads, f, l_note) in zip(own, self.own_cards):
            c = seats.card(a, self.feed.snap, self.seats.snap, now)
            facts = c["facts"]
            put(heads["margin"], "Votes short" if "short" in facts else "Votes ahead")
            if "short" in facts:
                facts["margin"] = facts.pop("short")
            put(l_name, c["name"])
            put(l_word, c["word"], c["color"])
            self._fill(f, facts)
            put(l_note, c["note"], c["ncolor"])

    def _build_own(self, own):
        box, self.own_cards = self.h_own, []
        for w in box.winfo_children():
            w.destroy()
        if own:
            label(box, "Your validator" if len(own) == 1 else "Your validators", 13, True).pack(anchor="w", pady=(0, self.px(8)))
        else:
            tk.Frame(box, bg=C["bg"], height=1).pack()      # an empty frame would keep its last height
        for a in own:
            card = tk.Frame(box, bg=C["panel"], padx=self.px(20), pady=self.px(14))
            card.pack(fill="x", pady=(0, self.px(10)))
            top = tk.Frame(card, bg=C["panel"])
            top.pack(fill="x")
            l_name = label(top, "", 16, True)
            l_name.pack(side="left")
            l_word = label(top, "", 11, True)
            l_word.pack(side="right", pady=(self.px(4), 0))
            grid = tk.Frame(card, bg=C["panel"])
            grid.pack(fill="x", pady=(self.px(8), self.px(8)))
            f = self._facts(grid, self.OWN, 100)
            heads = {k: f[k][0].master.winfo_children()[0] for k, _t in self.OWN}
            end = tk.Frame(card, bg=C["panel"])
            end.pack(fill="x")
            self._link(end, "Open in Slotwatch", lambda x=a: self.open_slotwatch(x), 11, True).pack(side="left")
            if a in self._more():
                self._link(end, "Stop tracking", lambda x=a: self.untrack_validator(x), 10).pack(side="left", padx=self.px(18))
            l_note = label(end, "", 10, color="mute")
            l_note.pack(side="right")
            self.own_cards.append((l_name, l_word, heads, f, l_note))

    def _build_cards(self, box, nodes):
        """Empty panels; _render_deployed fills them and changes only what is new."""
        for w in box.winfo_children():
            w.destroy()
        self.cards = []
        for i in range(2):
            box.columnconfigure(i, weight=1, uniform="d")
        for i, (name, role, known) in enumerate(nodes):
            card = tk.Frame(box, bg=C["panel"], padx=self.px(20), pady=self.px(16))
            card.grid(row=i // 2, column=i % 2, sticky="nsew", padx=(0, self.px(8)) if i % 2 == 0 else (self.px(8), 0),
                      pady=(0, self.px(14)))
            top = tk.Frame(card, bg=C["panel"])
            top.pack(fill="x")
            label(top, "Forger" if role == "forger" else "Relay", 16, True).pack(side="left")
            label(top, name, 10, color="mute").pack(side="left", padx=self.px(12), pady=(self.px(5), 0))
            l_word = label(top, "", 11, True)
            l_word.pack(side="right", pady=(self.px(4), 0))
            facts = tk.Frame(card, bg=C["panel"])
            facts.pack(fill="x", pady=(self.px(10), self.px(10)))
            f = self._facts(facts, (("height", "Height"), ("peers", "Peers"), ("disk", "Disk")) if role == "relay" else
                            (("block", "Last block"), ("link", "Relay link")) if known else
                            (("block", "Last block"), ("missed", "Missed"), ("earned", f"{UNIT} today"), ("link", "Relay link")), 90)
            bar = tk.Canvas(card, height=self.px(12), bg=C["strip"], highlightthickness=0, bd=0, width=100)
            bar.pack(fill="x")
            bar.rows, bar.key = [], None
            bar.bind("<Configure>", lambda _e, b=bar: self._uptime_bar(b, b.rows, 86400))
            l_note = wrap_to_width(label(card, "", 10, color="mute"))
            l_note.pack(fill="x", pady=(self.px(5), 0))
            self._link(card, f"Open {role}", lambda nm=name: self.open_node(nm), 11, True).pack(
                anchor="w", pady=(self.px(10), 0))
            self.cards.append((l_word, f, bar, l_note))

    def _uptime_bar(self, cv, rows, span):
        cv.delete("all")
        w, h, now = cv.winfo_width(), cv.winfo_height(), time.time()
        gap = max(900, span / 150)

        def X(ts):
            return (ts - now + span) / span * w
        for a, b in zip(rows, rows[1:] + [None]):
            end = min(b["ts"] if b else now, a["ts"] + gap)
            cv.create_rectangle(X(a["ts"]), 0, max(X(end), X(a["ts"]) + 2), h, outline="",
                                fill=C["made"] if a["active"] else C["miss"])

    def _fill(self, f, facts):
        """Write facts (from node_flows) into the labels f."""
        for k, (value, sub, color, subcolor) in facts.items():
            if k in f:
                put(f[k][0], value, color)
                put(f[k][1], sub, subcolor)

    def _home_events(self):
        box = getattr(self, "h_events", None)
        if box is None or not box.winfo_exists():
            return
        key = self._happened()
        if key == getattr(self, "_ev_key", None) and box.winfo_children():
            return
        self._ev_key = key
        for w in box.winfo_children():
            w.destroy()
        for t, x, c in key:
            tk.Frame(box, bg=C["rule"], height=1).pack(fill="x")
            r = tk.Frame(box, bg=C["bg"])
            r.pack(fill="x", pady=self.px(4))
            label(r, t, 10, color="mute", width=10).pack(side="left", anchor="n")
            wrap_to_width(label(r, x, 10, color=c)).pack(side="left", fill="x", expand=True)
        if not key:
            label(box, "Nothing yet. Alerts, upgrades, restarts and missed slots will be listed here.", 10,
                  color="mute").pack(anchor="w")

    # ------------------------------------------------------------ relay and forger pages
    def _build(self, M):
        head = tk.Frame(M, bg=C["bg"], padx=self.px(32), pady=self.px(14))
        head.pack(fill="x")
        self._link(head, "All nodes", lambda: self.show("home"), 10).pack(side="left", pady=(self.px(5), 0))
        self.l_mtitle = label(head, "Relay", 20, True)
        self.l_mtitle.pack(side="left", padx=self.px(16))
        self.l_msub = label(head, "", 10, color="mute")
        self.l_msub.pack(side="left", pady=(self.px(6), 0))
        ttk.Button(head, text="Alerts", command=self.open_alerts).pack(side="right")
        self.b_conn = ttk.Button(head, text="Connection", command=lambda: self._show_conn(not self.conn_open))
        self.b_conn.pack(side="right", padx=self.px(8))

        # connection: hidden until asked for, or until a node has to be added
        self.conn_slot = tk.Frame(M, bg=C["bg"], padx=self.px(32))
        self.conn_slot.pack(fill="x")
        tk.Frame(self.conn_slot, bg=C["bg"], height=1).pack()
        self.conn_open = False
        self.conn = con = ttk.Frame(self.conn_slot, style="Panel.TFrame", padding=14)
        self.v_host = tk.StringVar(value=self.cfg.get("host", ""))
        self.v_port = tk.StringVar(value=str(self.cfg.get("port", 22)))
        self.v_user = tk.StringVar(value=self.cfg.get("user", ""))
        self.v_role = tk.StringVar(value="Relay")
        for i, (lab, var, w) in enumerate((("VPS IP / host", self.v_host, 20), ("Port", self.v_port, 6),
                                           ("Username", self.v_user, 14))):
            ttk.Label(con, text=lab, style="Mute.TLabel").grid(row=0, column=i, sticky="w", padx=(0, 10))
            ttk.Entry(con, textvariable=var, width=w).grid(row=1, column=i, sticky="w", padx=(0, 10))
        ttk.Label(con, text="Role", style="Mute.TLabel").grid(row=0, column=3, sticky="w", padx=(0, 10))
        cbr = ttk.Combobox(con, textvariable=self.v_role, values=("Relay", "Forger"), state="readonly", width=8)
        cbr.grid(row=1, column=3, sticky="w", padx=(0, 10))
        cbr.bind("<<ComboboxSelected>>", lambda _e: self._apply_role())
        bf = ttk.Frame(con, style="Panel.TFrame")
        bf.grid(row=1, column=4, sticky="w", padx=(6, 0))
        self.b_keysetup = ttk.Button(bf, text="Set up key login", command=self.setup_key)
        self.b_connect = ttk.Button(bf, text="Connect", style="Accent.TButton",
                                    command=lambda: self.task(self._t_status, "Connecting"))
        for b in (self.b_keysetup, self.b_connect):
            b.pack(side="left", padx=(0, 6))
        nf = ttk.Frame(con, style="Panel.TFrame")
        nf.grid(row=2, column=0, columnspan=5, sticky="w", pady=(10, 0))
        ttk.Label(nf, text="Saved nodes", style="Mute.TLabel").pack(side="left", padx=(0, 6))
        self.v_node = tk.StringVar()
        self.cb_nodes = ttk.Combobox(nf, textvariable=self.v_node, state="readonly", width=30)
        self.cb_nodes.pack(side="left")
        self.cb_nodes.bind("<<ComboboxSelected>>", lambda _e: self.pick_node(self.v_node.get()))
        ttk.Button(nf, text="Save node", style="Back.TButton", command=self.save_node).pack(side="left", padx=(6, 0))
        ttk.Button(nf, text="Remove", style="Back.TButton", command=self.remove_node).pack(side="left", padx=(6, 0))
        self.v_watch = tk.BooleanVar(value=True)
        ttk.Checkbutton(nf, text="Watch with alerts", variable=self.v_watch,
                        command=self.toggle_watch).pack(side="left", padx=(12, 0))
        self.l_key = ttk.Label(nf, text="", style="Mute.TLabel")
        self.l_key.pack(side="left", padx=(16, 0))
        self._key_label()
        self._fill_nodes()

        # output: one line at the bottom, or the whole pane
        self.drawer = dr = tk.Frame(M, bg=C["bg"], padx=self.px(32))
        dr.pack(side="bottom", fill="x")
        tk.Frame(dr, bg=C["rule"], height=1).pack(fill="x")
        bar = tk.Frame(dr, bg=C["bg"])
        bar.pack(fill="x", pady=self.px(6))
        self.l_task = label(bar, "Ready", 10, True)
        self.l_task.pack(side="left")
        self.b_drawer = ttk.Button(bar, text="Show output", style="Back.TButton",
                                   command=lambda: self._show_output(not self.drawer_open))
        self.b_drawer.pack(side="right")
        self.b_clear = ttk.Button(bar, text="Clear", style="Back.TButton", command=lambda: self.out.delete("1.0", "end"))
        self.b_copy = ttk.Button(bar, text="Copy output", style="Back.TButton", command=self.copy_out)
        self.l_lastline = label(bar, "", 10, color="mute")
        self.l_lastline.pack(side="left", padx=self.px(14), fill="x", expand=True)
        self.drawer_open = False
        self.out_box = ob = tk.Frame(dr, bg=C["term"])
        self.out = tk.Text(ob, bg=C["term"], fg=C["termink"], insertbackground=C["termink"], height=13, borderwidth=0,
                           highlightthickness=0, font=MONO, relief="flat", wrap="word", padx=10, pady=8)
        sb = ttk.Scrollbar(ob, command=self.out.yview)
        self.out.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.out.pack(fill="both", expand=True)
        for tag, col in (("ok", C["t_ok"]), ("bad", C["t_bad"]), ("warn", C["t_warn"]),
                         ("me", C["t_me"]), ("dim", C["t_dim"])):
            self.out.tag_configure(tag, foreground=col)

        self.v_backup = tk.BooleanVar(value=bool(self.cfg.get("backup_db")))
        self.v_autodrop = tk.BooleanVar(value=bool(self.cfg["alerts"].get("auto_drop", True)))
        self.page_scroll = sc = Scroll(M)
        sc.pack(fill="both", expand=True)
        self.pages = {r: tk.Frame(sc.body, bg=C["bg"], pady=self.px(6)) for r in ("relay", "forger")}
        self.guards = {}
        self._build_relay(self.pages["relay"])
        self._build_forger(self.pages["forger"])
        self.pages["relay"].pack(fill="x", padx=sc.pad(self.px(32)))
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind_all(ev, self._wheel)
        self._refresh_buttons()
        if not getattr(self, "_hinted", False):
            self._hinted = True
            self.log("Fill in the VPS address and username, then Set up key login (once) and Connect.", "dim")

    def _show_conn(self, on):
        self._smooth(self._set_conn, on)

    def _set_conn(self, on):
        self.conn_open = on
        self.b_conn.config(text="Hide connection" if on else "Connection")
        if on:
            self.conn.pack(fill="x", pady=(0, self.px(12)))
        else:
            self.conn.pack_forget()

    def _show_output(self, on):
        if on != self.drawer_open:
            self._smooth(self._set_output, on)

    def _set_output(self, on):
        self.drawer_open = on
        self.b_drawer.config(text="Hide output" if on else "Show output")
        if on:
            self.out_box.pack(fill="x", pady=(0, self.px(8)))
            self.b_clear.pack(side="right", padx=self.px(6))
            self.b_copy.pack(side="right")
            self.l_lastline.pack_forget()
            self.out.see("end")
        else:
            for w in (self.out_box, self.b_clear, self.b_copy):
                w.pack_forget()
            self.l_lastline.pack(side="left", padx=self.px(14), fill="x", expand=True)

    def _guard_panel(self, parent, role):
        g = tk.Frame(parent, bg=C["panel"], padx=self.px(20), pady=self.px(14))
        title = wrap_to_width(label(g, "", 14, True))
        title.pack(fill="x")
        text = wrap_to_width(label(g, "", 11, color="mute"))
        text.pack(fill="x", pady=(self.px(3), self.px(10)))
        r = tk.Frame(g, bg=C["panel"])
        r.pack(fill="x")
        wait = ttk.Button(r, text="", style="Accent.TButton", command=lambda: self._wait_or_cancel(role))
        now = ttk.Button(r, text="Restart now", command=self.f_restart if role == "forger" else self.restart)
        now.pack(side="left")
        self.guards[role] = (title, text, wait, now)
        return g

    def _build_relay(self, P):
        P_ = self.px
        top = tk.Frame(P, bg=C["bg"])
        top.pack(fill="x")
        left = tk.Frame(top, bg=C["bg"])
        left.pack(side="left")
        label(left, "Height", 11, color="mute").pack(anchor="w")
        self.r_height = label(left, "-", 40, True)
        self.r_height.pack(anchor="w")
        self.r_sync = label(left, "", 12, True)
        self.r_sync.pack(anchor="w")
        right = tk.Frame(top, bg=C["bg"])
        right.pack(side="left", fill="x", expand=True, padx=(P_(56), 0), anchor="s")
        self.rstat = self._facts(right, (("peers", "Peers"), ("up", "Up"), ("disk", "Disk"), ("version", "Version"),
                                         ("alerts", "Alerts")), 110)
        rng = tk.Frame(P, bg=C["bg"])
        rng.pack(fill="x", pady=(P_(18), P_(4)))
        self.span, self.span_btns = 86400, {}
        for text, sec in RANGES:
            b = ttk.Button(rng, text=text, command=lambda s=sec: self._set_span(s))
            b.pack(side="left", padx=(0, P_(8)))
            self.span_btns[sec] = b
        self.chart = tk.Canvas(P, height=P_(230), bg=C["bg"], highlightthickness=0, bd=0)
        self.chart.pack(fill="x")
        self.chart.bind("<Configure>", lambda _e: self._draw_chart())
        self._guard_panel(P, "relay").pack(fill="x", pady=P_(14))
        self.relay_actions = []
        self._payout_panel(P).pack(fill="x", pady=(0, P_(14)))
        acts = tk.Frame(P, bg=C["bg"])
        acts.pack(fill="x", pady=(0, P_(10)))

        def btn(text, cmd, style="TButton", needs=True):
            b = ttk.Button(acts, text=text, command=cmd, style=style)
            b.pack(side="left", padx=(0, P_(8)))
            if needs:
                self.relay_actions.append(b)
            return b
        btn("Refresh", lambda: self.task(self._t_status, "Refreshing"))
        self.b_logs = btn("Live logs", self.toggle_logs)
        btn("Health check", lambda: self.task(self._t_script, "Health check", ops.HEALTH))
        self.b_upgrade = btn("Check for upgrade", lambda: self._upgrade_click(self.upgrade))
        self.b_term = btn("SSH terminal", self.open_terminal, needs=False)
        self.b_server = btn("Server and backups", lambda: self._server_menu(self.b_server), needs=False)
        btn("Reset database", self.reset_db, "Danger.TButton")

    def _payout_panel(self, P):
        """Voter rewards: state, figures, the last days and the buttons."""
        P_ = self.px
        box = tk.Frame(P, bg=C["bg"])
        top = tk.Frame(box, bg=C["bg"])
        top.pack(fill="x")
        label(top, "Voter rewards", 13, True).pack(side="left")
        self.pay_head = label(top, "", 11, True, "mute")
        self.pay_head.pack(side="left", padx=(P_(12), 0))
        self.pay_text = wrap_to_width(label(box, "", 10, color="mute"))
        self.pay_text.pack(fill="x", pady=(P_(2), P_(6)))
        self.pay_more = tk.Frame(box, bg=C["bg"])
        row = tk.Frame(self.pay_more, bg=C["bg"])
        row.pack(fill="x")
        self.pay_facts = self._facts(row, (("share", "Declared share"), ("balance", "Payout wallet"), ("next", "Next payout"),
                                           ("last", "Last payout")))
        self.pay_days = tk.Frame(self.pay_more, bg=C["bg"])
        self.pay_days.pack(fill="x", pady=(P_(4), 0))
        self.pay_row = tk.Frame(box, bg=C["bg"])
        self.pay_row.pack(fill="x", pady=(P_(6), 0))
        self.pay_btns = {}
        for k, text, cmd in (("preview", "Preview a payout...", self.pay_preview), ("set", "Set up...", self.pay_settings),
                             ("copy", "Copy payout address", self.pay_copy), ("phrase", "Recovery phrase...", self.pay_phrase)):
            self.pay_btns[k] = ttk.Button(self.pay_row, text=text, command=cmd)
        for k in ("preview", "set"):
            self.pay_btns[k].pack(side="left", padx=(0, P_(8)))
        self.relay_actions += [self.pay_btns[k] for k in ("preview", "set", "phrase")]
        self._pay_key = None
        return box

    def _show_payout(self):
        v = self._payout_view(self._current_node())
        put(self.pay_head, v["head"], v["color"])
        put(self.pay_text, v["text"])
        self._fill(self.pay_facts, v["facts"])
        key = v["on"], tuple(v["days"][:5])
        if key == self._pay_key:
            return
        self._pay_key = key
        self.pay_btns["set"].config(text="Settings..." if v["on"] else "Set up...")
        for k in ("copy", "phrase"):
            if v["on"]:
                self.pay_btns[k].pack(side="left", padx=(0, self.px(8)))
            else:
                self.pay_btns[k].pack_forget()
        if v["on"]:
            self.pay_more.pack(fill="x", before=self.pay_row)
        else:
            self.pay_more.pack_forget()
        for w in self.pay_days.winfo_children():
            w.destroy()
        for i, (at, total, text, color) in enumerate(v["days"][:5]):
            for c, (t, col) in enumerate(((at, "mute"), (total, "ink"), (text, color))):
                label(self.pay_days, t, 10, color=col).grid(row=i, column=c, sticky="w", padx=(0, self.px(18)))

    def pay_preview(self):
        n = self._pay_node()
        if n:
            title, text, fields = self._payout_share_form(n)
            got = self._ask_form(title, text, fields, "Preview", lambda f: self._payout_share(n, f))
            if got:
                self.task(self._t_payout_preview, "Previewing a payout", *got)

    def pay_settings(self):
        n = self._pay_node()
        if n:
            title, text, fields = self._payout_form(n)
            got = self._ask_form(title, text, fields, "Save", lambda f: self._payout_conf(n, f))
            if got:
                conf, phrase, password = got
                self.task(self._t_payout_apply, "Setting up voter rewards", password, conf, phrase)

    def pay_phrase(self):
        n = self._pay_node()
        pw = n and self._ask_password("Recovery phrase", f"Shows the recovery phrase of the payout wallet.\nEnter the password of {n['user']} "
                                      "on the relay (not stored).")
        if pw:
            self.task(self._t_payout_phrase, "Opening the payout wallet", pw)

    def pay_copy(self):
        w = self._payout_view(self._current_node())["wallet"]
        if w:
            self.clipboard_clear()
            self.clipboard_append(w)
            self.l_task.config(text="Payout address copied")

    def _pay_node(self):
        n = self._current_node()
        if not n:
            messagebox.showinfo("Voter rewards", "Save this node first (Connection > Save node).", parent=self)
        return n

    def _payout_done(self, address, phrase):
        """Show the payout address, and the recovery phrase unless the user typed it in."""
        d = self._dialog("Payout wallet")
        text = payouts.PHRASE_TEXT.split("\n\n")[0] if phrase else f"The payout wallet is ready. Send {UNIT} to this address to fund the payouts."
        ttk.Label(d, text=text, style="Panel.TLabel", justify="left", wraplength=self.px(520)).pack(anchor="w")
        for head, value, lines in (("Payout address", address, 2), ("Recovery phrase", phrase, 4)):
            if value:
                ttk.Label(d, text=head, style="H.TLabel").pack(anchor="w", pady=(self.px(12), self.px(2)))
                t = tk.Text(d, height=lines, width=58, wrap="word", font=MONO, bg=C["field"], fg=C["ink"], relief="flat", padx=8, pady=6)
                t.insert("1.0", value)
                t.config(state="disabled")
                t.pack(anchor="w")
        ttk.Button(d, text="I wrote it down" if phrase else "OK", style="Accent.TButton", command=d.destroy).pack(anchor="e", pady=(self.px(14), 0))
        d.grab_set()

    def _dialog(self, title):
        d = tk.Toplevel(self)
        d.title(title)
        d.configure(bg=C["panel"], padx=18, pady=14)
        d.transient(self)
        d.resizable(False, False)
        d.bind("<Escape>", lambda _e: d.destroy())
        return d

    def _ask_form(self, title, text, fields, button, check):
        """Ask for several values (fields as in node_payout_setup). Returns what check(values) makes of them, or None."""
        d = self._dialog(title)
        ttk.Label(d, text=text, style="Panel.TLabel", justify="left", wraplength=self.px(460)).pack(anchor="w")
        got, res, first = {}, {"v": None}, None
        for f in fields:
            ttk.Label(d, text=f["label"], style="Panel.TLabel").pack(anchor="w", pady=(self.px(10), 0))
            names = dict(f.get("options", ()))
            v = tk.StringVar(value=names.get(f.get("value"), f.get("value", "")))
            if names:
                w = ttk.Combobox(d, textvariable=v, values=list(names.values()), state="readonly", width=46)
            else:
                w = ttk.Entry(d, textvariable=v, width=48, show="•" if f["kind"] == "secret" else "")
            w.pack(anchor="w", pady=(self.px(2), 0))
            back = {b: a for a, b in names.items()}
            got[f["key"]] = lambda v=v, back=back: back.get(v.get(), v.get())
            first = first or w
        err = ttk.Label(d, text="", style="Panel.TLabel", foreground=C["brick"], wraplength=self.px(460), justify="left")
        err.pack(anchor="w", pady=(self.px(8), 0))

        def ok(_e=None):
            values = {k: g() for k, g in got.items()}
            if any(not values[f["key"]] and not f.get("optional") for f in fields):
                err.config(text="Fill in every field.")
                return
            try:
                res["v"] = check(values)
            except ValueError as e:
                err.config(text=str(e))
                return
            d.destroy()
        row = ttk.Frame(d, style="Panel.TFrame")
        row.pack(fill="x", pady=(self.px(10), 0))
        ttk.Button(row, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(row, text=button, style="Accent.TButton", command=ok).pack(side="right", padx=6)
        d.bind("<Return>", ok)
        first.focus_set()
        d.grab_set()
        self.wait_window(d)
        return res["v"]

    def _build_forger(self, P):
        P_ = self.px
        top = tk.Frame(P, bg=C["bg"])
        top.pack(fill="x")
        self.ring = Ring(top, P_(300))
        self.ring.pack(side="left", anchor="n", padx=(P_(8), P_(40)))
        right = tk.Frame(top, bg=C["bg"])
        right.pack(side="left", fill="both", expand=True)
        self._guard_panel(right, "forger").pack(fill="x")
        label(right, "Can it sign?", 13, True).pack(anchor="w", pady=(P_(14), P_(4)))
        self.checks = {}
        for k, (text, _bad) in self.CHECKS.items():
            tk.Frame(right, bg=C["rule"], height=1).pack(fill="x")
            r = tk.Frame(right, bg=C["bg"])
            r.pack(fill="x", pady=P_(3))
            mark = label(r, "?", 11, True, "mute", width=2)
            mark.pack(side="left")
            name = label(r, text, 11)
            name.pack(side="left")
            act = ttk.Button(r, text="", style="Back.TButton")
            val = label(r, "", 10, color="mute", anchor="e")
            val.pack(side="right")
            self.checks[k] = (mark, name, val, act)
        earn = tk.Frame(P, bg=C["bg"])
        earn.pack(fill="x", pady=(P_(8), 0))
        self.earn = self._facts(earn, (("today", "Earned today"), ("week", "Earned, last 7 days"),
                                       ("total", "Earned in total"), ("day", "A day at this rank")))
        low = tk.Frame(P, bg=C["bg"])
        low.pack(fill="x", pady=(P_(10), 0))
        low.columnconfigure(0, weight=6, uniform="l")
        low.columnconfigure(1, weight=5, uniform="l")
        a = tk.Frame(low, bg=C["bg"])
        a.grid(row=0, column=0, sticky="nsew", padx=(0, P_(40)))
        h = tk.Frame(a, bg=C["bg"])
        h.pack(fill="x")
        label(h, "Your slots, last 7 days", 13, True).pack(side="left")
        self.l_days = label(h, "", 10, color="mute")
        self.l_days.pack(side="left", padx=P_(12), pady=(P_(3), 0))
        self.days_cv = tk.Canvas(a, height=P_(7 * 22 + 4), bg=C["bg"], highlightthickness=0, bd=0, width=100)
        self.days_cv.pack(fill="x", pady=(P_(6), 0))
        self.days_cv.bind("<Configure>", lambda _e: self._show_days())
        b = tk.Frame(low, bg=C["bg"])
        b.grid(row=0, column=1, sticky="nsew")
        label(b, "Latest blocks", 13, True).pack(anchor="w", pady=(0, P_(4)))
        self.t_blocks = tk.Frame(b, bg=C["bg"])
        self.t_blocks.pack(fill="x")
        acts = tk.Frame(P, bg=C["bg"])
        acts.pack(fill="x", pady=(P_(8), P_(4)))
        self.forger_actions = []

        def btn(text, cmd, needs=True):
            w = ttk.Button(acts, text=text, command=cmd)
            w.pack(side="left", padx=(0, P_(8)))
            if needs:
                self.forger_actions.append(w)
            return w
        btn("Refresh", lambda: self.task(self._t_status, "Refreshing"))
        self.b_flogs = btn("Live logs", self.toggle_logs)
        btn("Run doctor", self.f_doctor)
        btn("Block report", self.f_blocks)
        self.b_fupgrade = btn("Check for upgrade", lambda: self._upgrade_click(self.f_upgrade))
        self.b_fterm = btn("SSH terminal", self.open_terminal, needs=False)
        self.b_fserver = btn("Server and passwords", lambda: self._server_menu(self.b_fserver), needs=False)

    def _server_menu(self, button):
        on = self.node is not None and self.node.alive() and not self.busy
        notes = ("Release notes", self.open_notes, bool(self.latest))
        common = [("Update Ubuntu", self.update_ubuntu, on), ("Reboot server", self.reboot, on)]
        pw = [("Change user password...", self.change_user_password, on),
              ("Change key passphrase...", self.change_key_passphrase, on)]
        if self.role() == "forger":
            self._menu(button, common + [("Open the relay's page", self.f_open_relay, True), None] + pw + [None, notes,
                       ("Remove --never-signed by itself after the first block", self.v_autodrop, self._f_autodrop)])
        else:
            self._menu(button, common + [("Install health check", self.install_health, on), None,
                       ("Download node key...", lambda: self.download("node.key"), on),
                       ("Download passphrase...", lambda: self.download("pass"), on), None] + pw + [None, notes,
                       ("Back up the database before an upgrade", self.v_backup, self._save_backup)])

    def _save_backup(self):
        self.cfg["backup_db"] = self.v_backup.get()
        ops.save_config(self.cfg)

    def _upgrade_click(self, run):
        if self._can_upgrade():
            run()
        else:
            self.task(self._t_check_upgrade, "Checking GitHub")

    def _refresh_buttons(self):
        connected = self.node is not None and self.node.alive()
        free = connected and not self.busy
        for b in self.relay_actions + self.forger_actions + [g[3] for g in self.guards.values()] + \
                [c[3] for c in self.checks.values()]:
            b.state(["!disabled"] if free else ["disabled"])
        if self.stop_logs is not None:
            getattr(self, "b_logs_cur", self.b_logs).state(["!disabled"])
        up = self._can_upgrade()
        self.b_upgrade.config(text=f"Upgrade {'both ' if self._linked_forger() else ''}to {self.latest['tag']}" if up else "Check for upgrade",
                              style="Accent.TButton" if up else "TButton")
        self.b_fupgrade.config(text=f"Upgrade both to {self.latest['tag']}" if up else "Check for upgrade",
                               style="Accent.TButton" if up else "TButton")
        for b in (self.b_keysetup, self.b_connect):
            b.state(["disabled"] if self.busy else ["!disabled"])
        for b in (self.b_term, self.b_fterm):
            b.state(["!disabled"] if Path(self.cfg["key"]).exists() else ["disabled"])

    def _apply_role(self):
        """Show the page of the current node's role."""
        role = self.role()
        for r, p in self.pages.items():
            if r != role:
                p.pack_forget()
        self.actions = self.forger_actions if role == "forger" else self.relay_actions
        self.b_logs_cur = self.b_flogs if role == "forger" else self.b_logs
        n = self._current_node()
        self.l_mtitle.config(text="Forger" if role == "forger" else "Relay")
        self.l_msub.config(text=watch.node_name(n) if n else "not saved yet")
        self._clear_page()
        ts_d = self.node_last.get(watch.node_name(n)) if n else None
        if ts_d and ts_d[1]:
            self.installed = self.installed or ops.installed_version(ts_d[1])
            (self._show_fstatus if role == "forger" else self._show_status)(ts_d[1])
        self._draw_chart()
        self._show_days()
        if getattr(self, "feed", None):
            self._show_earned()
        self._page_slot(self._slot_view() if getattr(self, "feed", None) else None)
        self._refresh_buttons()
        self.pages[role].pack(fill="x", padx=self.page_scroll.pad(self.px(32)))   # last: filled while it is hidden
        self.page_scroll.cv.yview_moveto(0)

    def _clear_page(self):
        put(self.r_height, "-")
        put(self.r_sync, "")
        for v, s in self.rstat.values():
            put(v, "-", "ink")
            put(s, "", "mute")
        for k in self.checks:
            self._check(k, None, "")
        self._show_payout()
        self._show_alert_stat()

    # ------------------------------------------------------------ status of the open node
    def _show_status(self, d):
        self.last_status = d
        h = d.get("height")
        put(self.r_height, f"{h:,}" if isinstance(h, int) else "-")
        text, col = self._relay_words(d)
        put(self.r_sync, text, col)
        ok, total = watch.peers_split(d.get("peers"))
        put(self.rstat["peers"][0], f"{ok} of {total}" if total != "" else "-", "brick" if ok == 0 else "ink")
        put(self.rstat["peers"][1], "responsive" if total != "" else "no recent peer check")
        self._fill(self.rstat, {"disk": self._disk_fact(d)})
        n = self._current_node()
        if n and d.get("reboot") != "yes":
            days = watch.disk_forecast(watch.load(n))
            if days is not None:
                put(self.rstat["disk"][1], f"full in about {days} days" if days < 60 else f"full in about {days // 30} months")
        self._show_payout()
        self._show_latest()
        self._show_alert_stat()
        self._draw_chart()
        self._refresh_buttons()

    def _check(self, k, ok, text, act=None):
        """One line of 'Can it sign?'. ok: True, False, 'wait' or None (not known)."""
        mark, name, val, b = self.checks[k]
        sym, col = {True: ("✓", "ok"), False: ("!", "brick"), "wait": ("…", "warn"), None: ("?", "mute")}[ok]
        put(mark, sym, col)
        put(name, self.CHECKS[k][ok is False], "brick" if ok is False else "ink")
        put(val, text, "brick" if ok is False else "mute")
        if act:
            b.config(text=act[0], command=act[1])
            b.pack(side="right", padx=(self.px(8), 0), before=val)
        else:
            b.pack_forget()

    def _show_fstatus(self, d):
        self.last_fstatus = d
        n = self._current_node()
        acts = {"fix": ("Fix first start...", self.f_fix_first), "drop": ("Remove --never-signed", self.f_drop)}
        for k, (ok, text, act) in self._sign_checks(d, n).items():
            self._check(k, ok, text, acts.get(act))
        put(self.l_msub, (watch.node_name(n) if n else "not saved yet") + (f", version {self.installed}" if self.installed else "")
            + (", reboot needed" if d.get("reboot") == "yes" else ""))
        self._show_alert_stat()
        self._refresh_buttons()

    def _show_latest(self):
        v, s = self.rstat["version"]
        up = self._can_upgrade()
        ver, _, pre = (self.installed or "").partition("-")
        put(v, ver or "-", "ink")
        put(s, pre + (f"\n{self.latest['tag']} is out" if up else
            "\nlatest" if self.latest and self.installed else ""), "warn" if up else "mute")
        self._refresh_buttons()

    def _show_alert_stat(self):
        v, sub = self.rstat["alerts"]
        al, n = self.cfg["alerts"], self._current_node()
        if not al.get("enabled"):
            text, col, line = "Off", "mute", "turn on in Alerts"
        elif not (n and n.get("watch")):
            text, col, line = "Off", "mute", "not watched, see Connection"
        else:
            pr = self.node_problems.get(watch.node_name(n))
            text, col, line = (f"{len(pr)} found", "brick", "; ".join(watch.TITLES.get(k, k) for k in pr)) if pr else \
                ("On", "ink", f"every {al['interval']} min")
        put(v, text, col)
        put(sub, line)

    # ------------------------------------------------------------ slot parts of the pages
    def _page_slot(self, v):
        role = self.role()
        if role == "forger":
            a, b, col, _line = self._slot_words(v)
            if b:
                under = f"Slot {v['mine']} of {v['seats']}" + (f", {hm(v['due'])}" if v["state"] == "before" else "")
                self.ring.draw(v, (a, b, under), "slot")
            else:
                big = {"Your block is made": "Made", "You missed your slot": "Missed", "No slot this round": "No slot"}.get(a, "")
                top = f"Round {v['round']:,}" if v else a
                self.ring.draw(v, (top, big or (f"{v['pos']}" if v else "-"),
                                   f"Next round in {slots.clock_text(v['round_left'])}" if v else ""),
                               "miss" if col == "miss" else "ink")
            self._check("seat", *self._seat_check(v))
        self._guard(role, v)

    def _guard(self, role, v):
        title, text, wait, now = self.guards[role]
        a, b, button = self._guard_words(role, v, self._current_node())
        put(title, a)
        put(text, b)
        if button:
            wait.config(text=button)
            if not wait.winfo_manager():
                wait.pack(side="left", padx=(0, self.px(8)), before=now)
        else:
            wait.pack_forget()

    def _wait_or_cancel(self, role):
        if self.pending:
            self.log(f">> {self.pending['label']} is cancelled", "warn")
            self.pending = None
        else:
            script = forger.FORGER_RESTART if role == "forger" else ops.RESTART
            lab = f"Restart of the {role}"
            self._wait_for_slot(lab, slots.RESTART_NEEDS, lambda: self.task(self._t_restart, f"Restarting {role}", script, role))
        self._page_slot(self._slot_view())

    def _wait_for_slot(self, text, needs, run):
        n = self._current_node()
        if not n:
            messagebox.showinfo("Wait for a safe moment", "Save this node first (Connection > Save node).", parent=self)
            return
        self.pending = {"node": watch.node_name(n), "label": text, "needs": needs, "run": run}
        self.log(f">> {text} waits for a safe moment", "me")

    def _run_pending(self, v):
        p = self.pending
        if not p or self.busy or not slots.safe(v, p["needs"]):
            return
        n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == p["node"]), None)
        if not n:
            self.pending = None
            return
        cur = self._current_node()
        if not cur or watch.node_name(cur) != p["node"]:
            self.pick_node(p["node"])  # connects; the next tick goes on when that is done
            return
        self.pending = None
        p["run"]()

    def _show_earned(self):
        self._fill(self.earn, self._earned_facts())

    def _show_days(self):
        cv = getattr(self, "days_cv", None)
        if cv is None or not getattr(self, "feed", None):
            return
        s = self.feed.snap
        ok = s.get("address") and s.get("address") == self._my_address() and s.get("counts") is not None
        own = (s.get("own") or [])[:5]
        key = (ok, cv.winfo_width(), C["bg"], tuple(s.get("missed") or ()), tuple(s.get("counts") or ()), tuple(own),
               sum(h <= s.get("final", 0) for _t, _r, h in own), int(time.time() // 600)) if ok else None
        if ok and key == self.days_key:
            return
        self.days_key = key
        cv.delete("all")
        for w in self.t_blocks.winfo_children():
            w.destroy()
        if not ok:
            put(self.l_days, "The history is not available right now." if s.get("history_error") or s.get("error")
                else "Reading the history..." if self._my_address() else "")
            return
        missed, counts, now = s["missed"], s["counts"], time.time()
        put(self.l_days, f"{len(missed)} missed of {sum(counts) + len(missed):,}")
        w, h = cv.winfo_width(), self.px(22)
        x0, x1 = self.px(58), w - self.px(84)
        for i, ((a, b, ms), made) in enumerate(zip(slots.by_day(missed, now), counts)):
            y = i * h + self.px(3)
            cv.create_text(0, y + self.px(8), anchor="w", fill=C["mute"], font=(FONT[0], 10),
                           text="Today" if b > now else time.strftime("%a %d", time.localtime(a)))
            cv.create_rectangle(x0, y, x1, y + self.px(15), fill=C["strip"], outline="")
            if made:
                cv.create_rectangle(x0, y, x0 + (x1 - x0) * (min(now, b) - a) / (b - a), y + self.px(15), outline="",
                                    fill=C["made"] if b > now else C["final"])
            for t in ms:
                x = x0 + (x1 - x0) * (t - a) / (b - a)
                cv.create_rectangle(x - 1, y, x + self.px(3), y + self.px(15), fill=C["miss"], outline="")
            cv.create_text(w - 2, y + self.px(8), anchor="e", font=(FONT[0], 10), fill=C["miss" if ms else "mute"],
                           text=f"{len(ms)} missed" if ms else f"{made} made" if made else "no slots")
        tb = self.t_blocks
        for c, (head, anchor) in enumerate((("Time", "w"), ("Round", "e"), ("Height", "e"), ("State", "w"))):
            tb.columnconfigure(c, weight=1)
            label(tb, head, 10, color="mute").grid(row=0, column=c, sticky=anchor, padx=(self.px(24) if c == 3 else 0, 0))
        for i, (t, rnd, height) in enumerate(s["own"][:5]):
            tk.Frame(tb, bg=C["rule"], height=1).grid(row=2 * i + 1, column=0, columnspan=4, sticky="ew", pady=self.px(3))
            final = height <= s.get("final", 0)
            for c, (x, anchor) in enumerate(((time.strftime("%H:%M:%S", time.localtime(t)), "w"), (f"{rnd:,}", "e"),
                                             (f"{height:,}", "e"), ("Final" if final else "Made", "w"))):
                label(tb, x, 11, c == 0).grid(row=2 * i + 2, column=c, sticky=anchor, padx=(self.px(24) if c == 3 else 0, 0))
        if not s["own"]:
            label(tb, "No block in the last 7 days.", 10, color="mute").grid(row=1, column=0, columnspan=4, sticky="w")

    # ------------------------------------------------------------ relay history
    def _set_span(self, sec):
        self.span = sec
        self._draw_chart()

    def _draw_chart(self):
        cv = self.chart
        for s, b in self.span_btns.items():
            style = "On.TButton" if s == self.span else "TButton"
            if str(b.cget("style")) != style:
                b.config(style=style)
        W, H = cv.winfo_width(), cv.winfo_height()
        n = self._current_node()
        if W < 50:
            return
        now = time.time()
        t0 = now - self.span
        rows = watch.load(n, t0) if n else []
        key = (watch.node_name(n) if n else "", self.span, W, H, C["bg"], len(rows), rows[-1]["ts"] if rows else 0)
        if key == self.chart_key and rows and self.rstat["up"][0].cget("text") != "-":
            return
        self.chart_key = key
        cv.delete("all")
        v, sub = self.rstat["up"]
        if not rows:
            put(v, "-")
            put(sub, "")
            cv.create_text(0, 20, anchor="nw", fill=C["mute"], font=(FONT[0], 11), width=W, text=(
                "No history for this range yet. Every check is recorded: a refresh here, and the background checks "
                "while Alerts are on."))
            return
        sm = watch.summary(rows)
        put(v, f"{sm['uptime']:.1f}%", "ink")
        put(sub, f"of {sm['checks']} checks")
        P = self.px

        def X(ts):
            return (ts - t0) / self.span * W
        gap = max(900, self.span / 100)

        def panel(top, bot, title, vals, color, note, lo, hi):
            cv.create_text(0, top, anchor="nw", text=title, fill=C["ink"], font=(FONT[0], 12, "bold"), tags="t")
            box = cv.bbox(cv.find_withtag("t")[-1])
            cv.create_text(box[2] + P(12), top + P(2), anchor="nw", text=note, fill=C["mute"], font=(FONT[0], 10))
            y0 = top + P(28)
            cv.create_line(0, bot, W, bot, fill=C["rule"])
            pts, last = [], None
            for r, val in list(zip(rows, vals)) + [(None, None)]:
                if val is None or (last and r["ts"] - last > gap):
                    if len(pts) >= 4:
                        cv.create_line(*pts, fill=C[color], width=P(2))
                    elif pts:
                        cv.create_oval(pts[0] - 2, pts[1] - 2, pts[0] + 2, pts[1] + 2, fill=C[color], outline="")
                    pts = []
                if val is not None:
                    pts += [X(r["ts"]), bot - P(2) - (min(val, hi) - lo) / ((hi - lo) or 1) * (bot - P(2) - y0)]
                    last = r["ts"]
        behind = [max(0, r["netheight"] - r["height"]) if r["netheight"] is not None and r["height"] is not None else None
                  for r in rows]
        most = max([b for b in behind if b is not None], default=0)
        mid = (H - P(24)) / 2
        panel(0, mid - P(8), "Blocks behind the network", behind, "made", f"{most:,} at most", 0, max(most, 10))
        peers = [r["peers_ok"] for r in rows]
        known = [p for p in peers if p is not None]
        panel(mid + P(6), H - P(24), "Responsive peers", peers, "final",
              f"between {min(known)} and {max(known)}" if known else "no peer checks", 0, max(known + [1]))
        fmt = "%H:%M" if self.span <= 86400 else "%d.%m."
        for i in range(5):
            cv.create_text(W * i / 4, H - P(8), anchor=("w", "center", "center", "center", "e")[i], fill=C["mute"],
                           font=(FONT[0], 10), text="Now" if i == 4 else time.strftime(fmt, time.localtime(t0 + self.span * i / 4)))

    # ------------------------------------------------------------ mini window
    def toggle_mini(self):
        if self.mini:
            self._close_mini()
            return
        m = self.mini = tk.Toplevel(self)
        m.title("Your slot")
        m.configure(bg=C["bg"], padx=self.px(16), pady=self.px(12))
        m.resizable(False, False)
        m.attributes("-topmost", True)
        if ops.is_windows():
            m.attributes("-toolwindow", True)
        top = tk.Frame(m, bg=C["bg"])
        top.pack(fill="x")
        big = tk.Frame(top, bg=C["bg"])
        big.pack(side="left")
        self.m_words = [label(big, "", 10, color="mute"), label(big, "", 28, True)]
        for w in self.m_words:
            w.pack(anchor="w")
        self.m_round = label(top, "", 10, color="mute", anchor="e", justify="right")
        self.m_round.pack(side="right", anchor="s", pady=(0, self.px(6)))
        self.m_strip = Strip(m, self.px(24), 1)
        self.m_strip.config(width=self.px(300))
        self.m_strip.pack(pady=self.px(6))
        self.m_nodes = tk.Frame(m, bg=C["bg"])
        self.m_nodes.pack(fill="x")
        self.m_node_labels = {}
        m.protocol("WM_DELETE_WINDOW", self._close_mini)
        m.bind("<Double-Button-1>", lambda _e: self._show_window())
        pos = self.cfg.get("mini_pos")
        if isinstance(pos, list) and len(pos) == 2 and 0 <= pos[0] < self.winfo_vrootwidth() - 80 \
                and 0 <= pos[1] < self.winfo_vrootheight() - 80:
            m.geometry(f"+{int(pos[0])}+{int(pos[1])}")
        self._mini_draw(self._slot_view())

    def _close_mini(self):
        m, self.mini = self.mini, None
        if m:
            self.cfg["mini_pos"] = [m.winfo_x(), m.winfo_y()]
            ops.save_config(self.cfg)
            m.destroy()
        if self.state() == "withdrawn" and self.tray is None:
            self._show_window()

    def _mini_draw(self, v):
        a, b, col, _line = self._slot_words(v)
        put(self.m_words[0], a if b else (f"Next round in {slots.clock_text(v['round_left'])}" if v else ""))
        short = {"Your block is made": "Block made", "You missed your slot": "Slot missed", "No slot this round": "No slot",
                 "Slot times not available": "No data"}
        put(self.m_words[1], b or (short.get(a) or ("Round" if v else a)), col)
        self.m_words[1].config(font=(FONT[0], 28 if b else 18, "bold"))
        put(self.m_round, f"Round {v['round']:,}\nslot {v['pos']} of {v['seats']}" if v else "")
        self.m_strip.draw(v)
        nodes = [("Relay", next((n for n in self.cfg["nodes"] if watch.role(n) == "relay"), None)),
                 ("Forger", self._my_forger())]
        for (kind, n), side in zip(nodes, ("left", "right")):
            if n and kind not in self.m_node_labels:
                f = tk.Frame(self.m_nodes, bg=C["bg"])
                f.pack(side=side)
                label(f, kind + " ", 10).pack(side="left")
                self.m_node_labels[kind] = label(f, "", 10, True)
                self.m_node_labels[kind].pack(side="left")
            if n:
                word, c, _why = self._node_state(n)
                put(self.m_node_labels[kind], word.lower(), c)

    def _redraw(self):
        """After a theme change: everything drawn by hand."""
        for cv in (self.h_strip, getattr(self, "m_strip", None) if self.mini else None):
            if cv:
                cv.draw(cv.view, True)
        self.ring.key = self._ev_key = None
        self._render_deployed()
        self._draw_chart()
        self._show_days()
        self._page_slot(self._slot_view())
