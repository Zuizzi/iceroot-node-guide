"""IceRoot Node Tool - control panel for a heartwood testnet relay on a VPS.

Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.
"""
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
import node_ops as ops  # noqa: E402
import node_setup as setup  # noqa: E402
import node_watch as watch  # noqa: E402
import node_update as upd  # noqa: E402
import node_forger as forger  # noqa: E402
import node_draft as draft  # noqa: E402

try:  # tray icon and notifications (Windows); the tool works without them
    import pystray
    from PIL import Image, ImageDraw
except Exception:  # noqa: BLE001
    pystray = None

VERSION = "2.0.8"


def _tray_icon_class():
    """pystray icon that also opens its menu on WM_CONTEXTMENU (keyboard menu key, some Windows 11 shells)."""
    base = pystray.Icon
    if not ops.is_windows():
        return base

    class TrayIcon(base):
        def _on_notify(self, wparam, lparam):
            if lparam == 0x007B:  # WM_CONTEXTMENU
                lparam = 0x0205  # handled like WM_RBUTTONUP
            return super()._on_notify(wparam, lparam)

    return TrayIcon
TOOL_REPO = "Zuizzi/iceroot-node-guide"
THEMES = {
    "light": {  # Axiom style, lighter and bluer
        "bg": "#eef4fb", "panel": "#ffffff", "ink": "#1a2436", "mute": "#6b7a90", "rule": "#d5dfec",
        "border": "#c4d1e3", "accent": "#2d6cdf", "accent_h": "#255fc4", "onaccent": "#ffffff",
        "hover": "#f1f6fd", "press": "#e1eaf7", "dis_bg": "#eef2f7", "dis_fg": "#a3afc0",
        "brick": "#c62828", "danger_h": "#fdecec", "ok": "#1a7f37", "warn": "#b54708", "field": "#ffffff",
        "faint": "#b6c3d4", "grid": "#e8eef6", "strip": "#e9eff7", "net": "#9ec0f2", "net_l": "#4f86df",
        "term": "#0f1d33", "termink": "#e3ebf7", "t_ok": "#7fd6a0", "t_bad": "#ff8f80", "t_warn": "#f3c46d",
        "t_me": "#9fc1ff", "t_dim": "#8796ad"},
    "dark": {
        "bg": "#0e1522", "panel": "#162032", "ink": "#e4ebf5", "mute": "#93a3b8", "rule": "#25324a",
        "border": "#33435d", "accent": "#4b8bff", "accent_h": "#3a78ea", "onaccent": "#ffffff",
        "hover": "#1d2a40", "press": "#22324c", "dis_bg": "#141d2c", "dis_fg": "#5d6b80",
        "brick": "#ff6b5e", "danger_h": "#2a1c22", "ok": "#4fc58b", "warn": "#f0b357", "field": "#0f1828",
        "faint": "#4a5a72", "grid": "#1f2b3e", "strip": "#1c2738", "net": "#3d6fc4", "net_l": "#6f9cf0",
        "term": "#0a101b", "termink": "#d7e1ee", "t_ok": "#7fd6a0", "t_bad": "#ff8f80", "t_warn": "#f3c46d",
        "t_me": "#9fc1ff", "t_dim": "#8796ad"},
}
C = dict(THEMES["light"])


def system_theme():
    """'dark' when Windows apps use the dark theme, else 'light'."""
    if not ops.is_windows():
        return "light"
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "light"


def use_theme(choice):
    name = system_theme() if choice not in ("light", "dark") else choice
    C.clear()
    C.update(THEMES[name])
    return name
FONT = ("Segoe UI", 10) if ops.is_windows() else ("DejaVu Sans", 10)
MONO = ("Consolas", 10) if ops.is_windows() else ("DejaVu Sans Mono", 9)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("IceRoot Node Tool")
        ico = ops.HERE / "icon.ico"
        if ops.is_windows() and ico.exists():
            try:
                self.iconbitmap(default=str(ico))
            except tk.TclError:
                pass
        self.configure(bg=C["bg"])
        self.minsize(1000, 680)
        self.geometry("1180x740")
        self.cfg = watch.migrate(ops.load_config())
        self.cfg.setdefault("theme", "system")
        ops.save_config(self.cfg)
        self.theme = use_theme(self.cfg["theme"])
        self.node = None
        self.q = queue.Queue()
        self.busy = False
        self.stop_logs = None
        self.latest = None
        self.installed = None
        self.engine = None
        self.setup_stop = None
        self.setup_failed = None
        self.setup_running = False
        self.setup_role = None
        self.draft_step = 0
        self.draft_job = None
        self.draft_restoring = False
        self.monitor_started = False
        self.tray = None
        self.tray_told = False
        self.node_problems = {}
        self.last_status = None
        self.step_states = {}
        self.cur_screen = "home"
        self.foot = None
        self.screens = {}
        self._build_all()
        self.after(100, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self.watcher = watch.Watcher(lambda: self.cfg, self._notify,
                                     lambda name, d, pr: self.ui(self._watch_status, name, d, pr),
                                     on_validator=lambda name, cur, n: self.ui(self._v_watch_result, cur, n))
        self.watcher.start()
        self._sync_tray()
        self._watch_draft()
        self.after(700, self._offer_resume)
        if "--tray" in sys.argv and self.tray:
            self.withdraw()
            self.show("monitor")
        else:
            self.show("home")
        self._last_upd_check = 0.0
        self._auto_update_check()

    # ------------------------------------------------------------ themes and layout
    def _build_all(self):
        if self.foot is not None:
            self.foot.destroy()
        for f in self.screens.values():
            f.destroy()
        self._style()
        self.foot = foot = ttk.Frame(self, padding=(16, 4, 16, 8))
        foot.pack(side="bottom", fill="x")
        ttk.Label(foot, text=f"v{VERSION}  |  Unofficial community tool by Zuizzi, not affiliated with or "
                  f"endorsed by IceRoot", foreground=C["mute"], font=(FONT[0], 8)).pack(side="left")
        lab = tk.Label(foot, text="What's new", bg=C["bg"], fg=C["accent"], cursor="hand2",
                       font=(FONT[0], 8, "underline"))
        lab.pack(side="left", padx=(12, 0))
        lab.bind("<Button-1>", lambda _e: self.whats_new())
        # shown on every screen once a newer version is published
        self.l_foot_update = tk.Label(foot, text="", bg=C["bg"], fg=C["brick"], cursor="hand2",
                                      font=(FONT[0], 8, "bold"))
        self.l_foot_update.bind("<Button-1>", lambda _e: self.show("home"))
        self.theme_labels = {}
        for label in ("Dark", "Light", "System"):
            key = label.lower()
            on = self.cfg.get("theme", "system") == key
            lab = tk.Label(foot, text=label, bg=C["bg"], fg=C["accent"] if on else C["mute"], cursor="hand2",
                           font=(FONT[0], 8, "bold" if on else "normal"))
            lab.pack(side="right", padx=(6, 0))
            self.theme_labels[key] = lab
            lab.bind("<Button-1>", lambda _e, k=key: self.set_theme(k))
        ttk.Label(foot, text="Theme:", foreground=C["mute"], font=(FONT[0], 8)).pack(side="right", padx=(18, 0))
        for label, url in (("docs.iceroot.com", "https://docs.iceroot.com/"), ("iceroot.com", "https://iceroot.com/")):
            lab = tk.Label(foot, text=label, bg=C["bg"], fg=C["accent"], cursor="hand2", font=(FONT[0], 8, "underline"))
            lab.pack(side="right", padx=(10, 0))
            lab.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))
        self.screens = {n: ttk.Frame(self) for n in ("home", "monitor", "setup", "validator")}
        self._build_home(self.screens["home"])
        self._build(self.screens["monitor"])
        self._build_setup(self.screens["setup"])
        self._build_validator(self.screens["validator"])
        self.after(60, self._title_bar)

    def _title_bar(self):
        """Dark window title bar on Windows 10/11 when the dark theme is on."""
        if not ops.is_windows():
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            val = ctypes.c_int(1 if self.theme == "dark" else 0)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        except Exception:  # noqa: BLE001
            pass

    def set_theme(self, choice):
        """Switch theme in place: restyle and recolour every widget; nothing is rebuilt or disconnected."""
        old = dict(C)
        self.cfg["theme"] = choice
        ops.save_config(self.cfg)
        self.theme = use_theme(choice)
        rev = {}
        for k, v in old.items():
            rev.setdefault(v.lower(), k)
        self._style()
        self._recolor(self, rev)
        for key, lab in self.theme_labels.items():
            on = self.cfg["theme"] == key
            lab.config(fg=C["accent"] if on else C["mute"], font=(FONT[0], 8, "bold" if on else "normal"))
        for w in self.winfo_children():
            if isinstance(w, HistoryWindow):
                w.draw()
        self._title_bar()
        self._update_tray_icon()

    COLOR_OPTS = ("background", "foreground", "bg", "fg", "highlightbackground", "highlightcolor",
                  "insertbackground", "selectbackground", "selectforeground", "activebackground",
                  "activeforeground", "disabledforeground", "troughcolor")

    def _recolor(self, w, rev):
        def new(val):
            k = rev.get(str(val).lower())
            return C[k] if k else None
        for opt in self.COLOR_OPTS:
            try:
                val = w.cget(opt)
            except (tk.TclError, AttributeError, ValueError):
                continue
            nv = new(val) if val not in ("", None) else None
            if nv:
                try:
                    w.configure(**{opt: nv})
                except tk.TclError:
                    pass
        if isinstance(w, tk.Canvas):
            for item in w.find_all():
                for opt in ("fill", "outline"):
                    try:
                        nv = new(w.itemcget(item, opt))
                    except tk.TclError:
                        continue
                    if nv:
                        w.itemconfigure(item, **{opt: nv})
        if isinstance(w, tk.Text):
            for tag in w.tag_names():
                for opt in ("foreground", "background"):
                    nv = new(w.tag_cget(tag, opt))
                    if nv:
                        w.tag_configure(tag, **{opt: nv})
        for child in w.winfo_children():
            self._recolor(child, rev)

    def show(self, name):
        self.cur_screen = name
        for n, f in self.screens.items():
            if n != name:
                f.pack_forget()
        self.screens[name].pack(fill="both", expand=True)
        if name == "validator":
            relays = [watch.node_name(n) for n in self.cfg["nodes"] if watch.role(n) == "relay"]
            self.cb_vnode["values"] = relays
            if self.vv["node"].get() not in relays:
                # the page talks to a relay's API; a forger (or nothing) picked before means its relay
                cur = next((n for n in self.cfg["nodes"] if watch.node_name(n) == (self.vv["node"].get()
                                                                                    or self.cfg.get("current"))), None)
                pick = cur.get("relay") if cur and watch.role(cur) == "forger" else None
                self.vv["node"].set(pick if pick in relays else (relays[0] if relays else ""))
        if name == "monitor":
            self.v_host.set(self.cfg.get("host", ""))
            self.v_port.set(str(self.cfg.get("port", 22)))
            self.v_user.set(self.cfg.get("user", ""))
            self._key_label()
            self._fill_nodes()
            n = self._current_node()
            if n:
                self.v_role.set("Forger" if watch.role(n) == "forger" else "Relay")
            self._apply_role()
            self._show_alert_stat()
            self._refresh_buttons()
            if not self.monitor_started and self.cfg.get("host") and self.cfg.get("user") \
                    and Path(self.cfg["key"]).exists():
                self.after(200, lambda: self.task(self._t_status, "Connecting"))
            self.monitor_started = True

    # ------------------------------------------------------------ look
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        self.configure(bg=C["bg"])
        s.configure(".", font=FONT, background=C["bg"], foreground=C["ink"])
        s.configure("TFrame", background=C["bg"])
        s.configure("Panel.TFrame", background=C["panel"])
        s.configure("TLabel", background=C["bg"])
        s.configure("Panel.TLabel", background=C["panel"])
        s.configure("Mute.TLabel", background=C["panel"], foreground=C["mute"], font=(FONT[0], 9))
        s.configure("Val.TLabel", background=C["panel"], font=(FONT[0], 11, "bold"))
        s.configure("H.TLabel", background=C["panel"], font=(FONT[0], 10, "bold"))
        s.configure("Title.TLabel", font=(FONT[0], 17, "bold"))
        s.configure("TButton", padding=(10, 4), background=C["panel"], foreground=C["ink"],
                    bordercolor=C["border"], lightcolor=C["panel"], darkcolor=C["panel"], relief="solid",
                    borderwidth=1, focuscolor=C["accent"])
        s.map("TButton", background=[("disabled", C["dis_bg"]), ("pressed", C["press"]), ("active", C["hover"])],
              foreground=[("disabled", C["dis_fg"])], bordercolor=[("active", C["accent"])])
        s.configure("Accent.TButton", background=C["accent"], foreground=C["onaccent"], bordercolor=C["accent"],
                    lightcolor=C["accent"], darkcolor=C["accent"])
        s.map("Accent.TButton", background=[("disabled", C["dis_bg"]), ("pressed", C["accent_h"]),
                                            ("active", C["accent_h"])],
              foreground=[("disabled", C["dis_fg"])], bordercolor=[("disabled", C["border"])])
        s.configure("Danger.TButton", foreground=C["brick"], bordercolor=C["brick"],
                    font=(FONT[0], 10, "bold"))
        s.map("Danger.TButton", background=[("active", C["danger_h"])], bordercolor=[("active", C["brick"])],
              foreground=[("disabled", C["dis_fg"])])
        s.configure("TEntry", fieldbackground=C["field"], foreground=C["ink"], bordercolor=C["border"],
                    lightcolor=C["field"], darkcolor=C["field"], insertcolor=C["ink"], padding=4)
        s.map("TEntry", fieldbackground=[("disabled", C["dis_bg"])], foreground=[("disabled", C["dis_fg"])],
              bordercolor=[("focus", C["accent"])])
        s.configure("TCombobox", fieldbackground=C["field"], foreground=C["ink"], background=C["panel"],
                    bordercolor=C["border"], arrowcolor=C["ink"], lightcolor=C["field"], darkcolor=C["field"])
        s.map("TCombobox", fieldbackground=[("readonly", C["field"])], foreground=[("readonly", C["ink"])],
              selectbackground=[("readonly", C["field"])], selectforeground=[("readonly", C["ink"])])
        self.option_add("*TCombobox*Listbox.background", C["field"])
        self.option_add("*TCombobox*Listbox.foreground", C["ink"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["accent"])
        s.configure("TCheckbutton", background=C["panel"], foreground=C["ink"], indicatorbackground=C["field"],
                    indicatorforeground=C["accent"], upperbordercolor=C["border"], lowerbordercolor=C["border"])
        s.map("TCheckbutton", background=[("active", C["panel"])], indicatorbackground=[("selected", C["field"])])
        s.configure("TRadiobutton", background=C["panel"], foreground=C["ink"], indicatorbackground=C["field"],
                    indicatorforeground=C["accent"], upperbordercolor=C["border"], lowerbordercolor=C["border"])
        s.map("TRadiobutton", background=[("active", C["panel"])], indicatorbackground=[("selected", C["field"])])
        for sb in ("TScrollbar", "Vertical.TScrollbar"):
            s.configure(sb, background=C["border"], troughcolor=C["panel"], bordercolor=C["panel"],
                        arrowcolor=C["mute"], lightcolor=C["border"], darkcolor=C["border"], gripcount=0)
            s.map(sb, background=[("active", C["faint"])])
        s.configure("Back.TButton", padding=(8, 2), font=(FONT[0], 9))
        s.configure("Big.TLabel", font=(FONT[0], 24, "bold"))
        s.configure("TileT.TLabel", background=C["panel"], font=(FONT[0], 15, "bold"))
        s.configure("TileD.TLabel", background=C["panel"], foreground=C["mute"], font=(FONT[0], 10))
        s.configure("Hint.TLabel", background=C["panel"], foreground=C["mute"], font=(FONT[0], 8))

    def _build(self, M):
        top = ttk.Frame(M, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        ttk.Button(top, text="< Start", style="Back.TButton", command=lambda: self.show("home")).pack(
            side="left", padx=(0, 12), pady=(4, 0))
        self.l_mtitle = ttk.Label(top, text="Relay node", style="Title.TLabel")
        self.l_mtitle.pack(side="left")
        self.l_msub = ttk.Label(top, text="heartwood testnet relay", foreground=C["mute"])
        self.l_msub.pack(side="left", padx=10, pady=(6, 0))
        self.b_history = ttk.Button(top, text="History", command=self.open_history)
        self.b_history.pack(side="right", pady=(4, 0))
        ttk.Button(top, text="Alerts and tray...", command=self.open_alerts).pack(side="right", padx=6, pady=(4, 0))

        # connection
        con = ttk.Frame(M, style="Panel.TFrame", padding=12)
        con.pack(fill="x", padx=16)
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
        self.b_term = ttk.Button(bf, text="Open SSH terminal", command=self.open_terminal)
        for b in (self.b_keysetup, self.b_connect, self.b_term):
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

        # status strip
        self.strips = {}
        self.stat, self.fstat = {}, {}
        self.strip_slot = ttk.Frame(M)
        self.strip_slot.pack(fill="x", padx=16, pady=(8, 0))
        for role, target, items in (
                ("relay", self.stat, (("relay", "Relay"), ("sync", "Sync"), ("peers", "Peers"),
                                      ("version", "Version"), ("latest", "Latest release"),
                                      ("server", "Server"), ("alerts", "Alerts"))),
                ("forger", self.fstat, (("forger", "Forger"), ("signing", "Signing record"), ("link", "Relay link"),
                                        ("validator", "Validator"), ("version", "Version"),
                                        ("server", "Server"), ("alerts", "Alerts")))):
            st = ttk.Frame(self.strip_slot, style="Panel.TFrame", padding=(12, 8))
            self.strips[role] = st
            for i, (k, lab) in enumerate(items):
                f = ttk.Frame(st, style="Panel.TFrame")
                f.grid(row=0, column=i, sticky="nw", padx=(0, 14))
                st.columnconfigure(i, weight=1)
                ttk.Label(f, text=lab, style="Mute.TLabel").pack(anchor="w")
                v = ttk.Label(f, text="-", style="Val.TLabel")
                v.pack(anchor="w")
                sub = ttk.Label(f, text="", style="Mute.TLabel", wraplength=150 if k != "signing" else 210)
                sub.pack(anchor="w")
                target[k] = (v, sub)
        self.strips["relay"].pack(fill="x")

        # body: actions + output
        body = ttk.Frame(M, padding=(16, 8, 16, 0))
        body.pack(fill="both", expand=True)
        self.left_slot = ttk.Frame(body)
        self.left_slot.pack(side="left", fill="y")
        left = ttk.Frame(body, style="Panel.TFrame", padding=(12, 6, 12, 12))
        self.lefts = {"relay": left}
        left.pack(in_=self.left_slot, fill="y", expand=True)
        self.actions = []
        cols = {}

        def group(title, col, row):
            f = ttk.Frame(left, style="Panel.TFrame")
            f.grid(row=row, column=col, sticky="nw", padx=(0 if col == 0 else 12, 0))
            ttk.Label(f, text=title, style="H.TLabel").pack(anchor="w", pady=(8, 3))
            cols["cur"] = f
            return f

        def btn(text, cmd, style="TButton"):
            b = ttk.Button(cols["cur"], text=text, command=cmd, style=style, width=22)
            b.pack(anchor="w", pady=2)
            self.actions.append(b)
            return b

        group("Node", 0, 0)
        btn("Refresh status", lambda: self.task(self._t_status, "Refreshing"))
        btn("Health check", lambda: self.task(self._t_script, "Health check", ops.HEALTH))
        self.b_logs = btn("Live logs", self.toggle_logs)
        btn("Restart relay", self.restart)
        g = group("Upgrade", 1, 0)
        btn("Check for upgrade", lambda: self.task(self._t_check_upgrade, "Checking GitHub"))
        self.b_upgrade = btn("Upgrade", self.upgrade, "Accent.TButton")
        self.v_backup = tk.BooleanVar(value=bool(self.cfg.get("backup_db")))
        ttk.Checkbutton(g, text="Back up database first", variable=self.v_backup).pack(anchor="w", pady=(2, 0))
        self.b_notes = ttk.Button(g, text="Release notes", width=22, command=self.open_notes)
        self.b_notes.pack(anchor="w", pady=2)
        group("Server", 0, 1)
        btn("Update Ubuntu", self.update_ubuntu)
        btn("Reboot server", self.reboot)
        btn("Install health check", self.install_health)
        group("Backup", 1, 1)
        btn("Download node key...", lambda: self.download("node.key"))
        btn("Download passphrase...", lambda: self.download("pass"))
        g = group("Danger zone", 0, 2)
        btn("Reset database...", self.reset_db, "Danger.TButton")
        ttk.Label(g, text="Deletes the chain data;\nthe node key is kept.", style="Mute.TLabel").pack(anchor="w")
        group("Passwords", 1, 2)
        btn("Change user password...", self.change_user_password)
        btn("Change key passphrase...", self.change_key_passphrase)
        self.relay_actions = self.actions

        # forger actions
        left = ttk.Frame(body, style="Panel.TFrame", padding=(12, 6, 12, 12))
        self.lefts["forger"] = left
        self.actions = []
        group("Forger", 0, 0)
        btn("Refresh status", lambda: self.task(self._t_status, "Refreshing"))
        self.b_flogs = btn("Live logs", self.toggle_logs)
        btn("Restart forger", self.f_restart)
        btn("Doctor (signing record)", self.f_doctor)
        g = group("Blocks", 1, 0)
        self.b_ffix = btn("Fix first start...", self.f_fix_first)
        self.b_fdrop = btn("Remove --never-signed", self.f_drop, "Accent.TButton")
        self.v_autodrop = tk.BooleanVar(value=bool(self.cfg["alerts"].get("auto_drop", True)))
        ttk.Checkbutton(g, text="Remove it automatically", variable=self.v_autodrop,
                        command=self._f_autodrop).pack(anchor="w", pady=(2, 0))
        btn("Blocks (7 days)", self.f_blocks)
        g = group("Upgrade", 0, 1)
        btn("Check for upgrade", lambda: self.task(self._t_check_upgrade, "Checking GitHub"))
        self.b_fupgrade = btn("Upgrade relay + forger", self.f_upgrade, "Accent.TButton")
        ttk.Label(g, text="Documented order: forger stops,\nrelay updates and syncs,\nforger updates and starts.",
                  style="Mute.TLabel").pack(anchor="w")
        group("Server", 1, 1)
        btn("Update Ubuntu", self.update_ubuntu)
        btn("Reboot server", self.reboot)
        btn("Open relay page", self.f_open_relay)
        group("Passwords", 0, 2)
        btn("Change user password...", self.change_user_password)
        btn("Change key passphrase...", self.change_key_passphrase)
        self.forger_actions = self.actions
        self.actions = self.relay_actions

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        head = ttk.Frame(right)
        head.pack(fill="x")
        self.l_task = ttk.Label(head, text="Ready", foreground=C["mute"])
        self.l_task.pack(side="left")
        ttk.Button(head, text="Clear", command=lambda: self.out.delete("1.0", "end")).pack(side="right")
        ttk.Button(head, text="Copy output", command=self.copy_out).pack(side="right", padx=6)
        self.out = tk.Text(right, bg=C["term"], fg=C["termink"], insertbackground=C["termink"],
                           font=MONO, relief="flat", wrap="word", padx=10, pady=8)
        sb = ttk.Scrollbar(right, command=self.out.yview)
        self.out.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", pady=(6, 0))
        self.out.pack(fill="both", expand=True, pady=(6, 0))
        for tag, col in (("ok", C["t_ok"]), ("bad", C["t_bad"]), ("warn", C["t_warn"]),
                         ("me", C["t_me"]), ("dim", C["t_dim"])):
            self.out.tag_configure(tag, foreground=col)
        self._refresh_buttons()
        if not getattr(self, "_hinted", False):
            self._hinted = True
            self.log("Fill in the VPS address and username, then Set up key login (once) and Connect.", "dim")

    # ------------------------------------------------------------ helpers
    def _key_label(self):
        k = Path(self.cfg["key"])
        self.l_key.config(text=f"SSH key: {k.name}" + ("" if k.exists() else " (not created yet)"))

    def log(self, text, tag=None):
        self.q.put(("log", text, tag))

    def _write(self, text, tag=None):
        if tag is None:
            low = text.lower()
            tag = ("ok" if "[ ok ]" in low or text.startswith(">> ") and "done" in low else
                   "bad" if text.startswith("!!") or "[fail]" in low or " error" in low else
                   "warn" if "[warn]" in low else "me" if text.startswith(">> ") else None)
        self.out.insert("end", text + "\n", tag or ())
        if int(self.out.index("end-1c").split(".")[0]) > 5000:
            self.out.delete("1.0", "1000.0")
        self.out.see("end")

    def _pump(self):
        try:
            while True:
                kind, *a = self.q.get_nowait()
                if kind == "log":
                    self._write(*a)
                elif kind == "call":
                    a[0](*a[1:])
                elif kind == "slog":
                    self._swrite(*a)
        except queue.Empty:
            pass
        self.after(80, self._pump)

    def ui(self, fn, *a):
        self.q.put(("call", fn, *a))

    def _conn_fields(self):
        host, user = self.v_host.get().strip(), self.v_user.get().strip()
        try:
            port = int(self.v_port.get().strip() or 22)
        except ValueError:
            raise ValueError("Port must be a number.")
        if not host or not user:
            raise ValueError("Fill in the VPS address and the username first.")
        self.cfg.update(host=host, port=port, user=user, backup_db=self.v_backup.get())
        ops.save_config(self.cfg)
        return host, port, user

    def role(self):
        return "forger" if self.v_role.get() == "Forger" else "relay"

    def _apply_role(self):
        """Show the status strip and the actions of the current node's role."""
        role = self.role()
        for r in ("relay", "forger"):
            if r != role:
                self.strips[r].pack_forget()
                self.lefts[r].pack_forget()
        self.strips[role].pack(fill="x")
        self.lefts[role].pack(in_=self.left_slot, fill="y", expand=True)
        self.actions = self.forger_actions if role == "forger" else self.relay_actions
        self.b_logs_cur = self.b_flogs if role == "forger" else self.b_logs
        n = self._current_node()
        title = ("Forger node" if role == "forger" else "Relay node") + (f": {watch.node_name(n)}" if n else "")
        self.l_mtitle.config(text=title)
        self.l_msub.config(text="consensus key, signs blocks through its relay" if role == "forger"
                           else "heartwood testnet relay")
        if role == "forger":
            self.b_history.pack_forget()
        elif not self.b_history.winfo_ismapped():
            self.b_history.pack(side="right", pady=(4, 0))
        self._refresh_buttons()

    def _refresh_buttons(self):
        connected = self.node is not None and self.node.alive()
        for b in self.relay_actions + self.forger_actions:
            b.state(["!disabled"] if connected and not self.busy else ["disabled"])
        if self.stop_logs is not None:
            getattr(self, "b_logs_cur", self.b_logs).state(["!disabled"])
        fs = getattr(self, "last_fstatus", None)
        st = forger.signing_state(fs)[0] if fs else None
        if not (connected and not self.busy and st == "drop"):
            self.b_fdrop.state(["disabled"])
        if not (connected and not self.busy and st in ("missing", None)):
            self.b_ffix.state(["disabled"])
        can_fup = (connected and not self.busy and self.latest and self.installed
                   and ops.is_newer(self.latest["version"], self.installed))
        self.b_fupgrade.state(["!disabled"] if can_fup else ["disabled"])
        self.b_fupgrade.config(text=f"Upgrade both to {self.latest['tag']}" if can_fup else "Upgrade relay + forger")
        can_up = (connected and not self.busy and self.latest and self.installed
                  and ops.is_newer(self.latest["version"], self.installed))
        self.b_upgrade.state(["!disabled"] if can_up else ["disabled"])
        self.b_upgrade.config(text=f"Upgrade to {self.latest['tag']}" if can_up else "Upgrade")
        self.b_notes.state(["!disabled"] if self.latest else ["disabled"])
        for b in (self.b_keysetup, self.b_connect):
            b.state(["disabled"] if self.busy else ["!disabled"])
        self.b_term.state(["!disabled"] if Path(self.cfg["key"]).exists() else ["disabled"])

    def task(self, fn, label, *a):
        if self.busy:
            return
        try:
            fields = self._conn_fields()
        except ValueError as e:
            messagebox.showwarning("IceRoot Node Tool", str(e), parent=self)
            return
        self.busy = True
        self.l_task.config(text=label + "...")
        self._refresh_buttons()
        self.log(f"\n== {label}  {time.strftime('%H:%M:%S')}", "dim")

        def run():
            try:
                fn(fields, *a)
            except ops.UnknownHost as e:
                self.ui(self._ask_trust, e, fn, label, a)
            except Exception as e:  # noqa: BLE001
                msg = str(e) or e.__class__.__name__
                if "Authentication failed" in msg:
                    msg += "  (Use Set up key login first.)"
                self.log("!! " + msg, "bad")
            finally:
                self.ui(self._done)
        threading.Thread(target=run, daemon=True).start()

    def _done(self):
        self.busy = False
        self.l_task.config(text="Ready" if self.stop_logs is None else "Streaming live logs")
        self._refresh_buttons()

    def _ask_trust(self, e, fn, label, a):
        ok = messagebox.askyesno(
            "New server key",
            f"First connection to {e.hostname}.\n\nServer key fingerprint:\n{e.key.get_name()} "
            f"{ops.fingerprint(e.key)}\n\nTo be sure it is your VPS, you can compare it on the server "
            "(as root, in Termius) with:\nssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n\n"
            "Trust this server and continue?", parent=self)
        if ok:
            ops.trust_host(e.hostname, e.key)
            self.after(50, lambda: self.task(fn, label, *a))

    def _ensure_node(self, fields):
        host, port, user = fields
        n = self.node
        if not (n and n.alive() and (n.host, n.port, n.user) == (host, port, user)):
            if not Path(self.cfg["key"]).exists():
                raise RuntimeError("No SSH key yet. Use Set up key login first.")
            if n:
                n.close()
            self.node = ops.Node(host, port, user, self.cfg["key"]).connect()
            self.log(f">> Connected to {user}@{host}:{port} with key", "ok")
        return self.node

    # ------------------------------------------------------------ tasks (worker threads)
    def _t_status(self, fields):
        n = self._ensure_node(fields)
        if self.role() == "forger":
            d = forger.parse_forger_status(n.run(forger.FORGER_STATUS)[1])
            self.installed = ops.installed_version(d)
            self.ui(self._show_fstatus, d)
            st, text = forger.signing_state(d)
            self.log(f"   forger {d.get('active') or 'unknown'} | relay link {d.get('link') or '?'} | "
                     f"{d.get('records')} signing record(s){' | --never-signed on' if d.get('never_signed') == 'yes' else ''}")
            self.log(("   " if st in ("ok", "first") else "!! ") + text, None if st in ("ok", "first") else "warn")
            if d.get("refuse"):
                self.log("!! last refusal in the log: " + d["refuse"], "bad")
            return
        rc, out = n.run(ops.STATUS)
        d = ops.parse_status(out)
        self.installed = ops.installed_version(d)
        host, port, user = fields
        try:
            watch.record({"host": host, "port": port, "user": user}, d)
        except OSError:
            pass
        self.ui(self._show_status, d)
        self.log(self._status_text(d))

    def _status_text(self, d):
        bits = [f"relay {d.get('active') or 'unknown'}"]
        if d.get("api_ok"):
            bits.append(f"height {d.get('height')} {'synced' if d.get('synced') else 'syncing'}")
            if d.get("genesis_ok") is False or d.get("chain_ok") is False:
                bits.append("WRONG CHAIN")
        else:
            bits.append("API not answering")
        if d.get("peers"):
            bits.append(d["peers"] + " responsive")
        return "   " + " | ".join(bits)

    def _show_status(self, d):
        self.last_status = d
        act = d.get("active") or "unknown"
        v, s = self.stat["relay"]
        v.config(text=act.capitalize(), foreground=C["ok"] if act == "active" else C["brick"])
        since = (d.get("since") or "").split()
        s.config(text=("since " + " ".join(since[1:3]) if len(since) >= 3 else "") +
                 (f", {d['restarts']} restarts" if d.get("restarts") not in (None, "", "0") else ""))
        v, s = self.stat["sync"]
        if not d.get("api_ok"):
            v.config(text="No API", foreground=C["brick"]); s.config(text="node not answering")
        elif d.get("genesis_ok") is False or d.get("chain_ok") is False:
            v.config(text="Wrong chain", foreground=C["brick"]); s.config(text="check genesis / chain id")
        else:
            v.config(text="Synced" if d.get("synced") else "Syncing",
                     foreground=C["ok"] if d.get("synced") else C["warn"])
            nh = f" / network {d['netheight']}" if d.get("netheight") else ""
            s.config(text=f"height {d.get('height')}{nh}")
        v, s = self.stat["peers"]
        p = d.get("peers") or ""
        v.config(text=p.split(" of ")[0] + (" / " + p.split(" of ")[1].split()[0] if " of " in p else "")
                 if p else "-", foreground=C["ink"])
        s.config(text="responsive" if p else "no recent peer check")
        v, s = self.stat["version"]
        v.config(text=self.installed or "?", foreground=C["ink"])
        s.config(text="")
        v, s = self.stat["server"]
        warn = d.get("reboot") == "yes" or (d.get("disk") or "0").isdigit() and int(d.get("disk") or 0) >= 85
        v.config(text="Reboot needed" if d.get("reboot") == "yes" else f"Disk {d.get('disk')}%",
                 foreground=C["warn"] if warn else C["ink"])
        s.config(text=f"RAM {d.get('mem', '').replace(' of ', ' / ')}")
        self._show_latest()
        self._show_alert_stat()

    def _show_fstatus(self, d):
        self.last_fstatus = d
        act = d.get("active") or "unknown"
        v, s = self.fstat["forger"]
        v.config(text=act.capitalize(), foreground=C["ok"] if act == "active" else C["brick"])
        since = (d.get("since") or "").split()
        s.config(text=("since " + " ".join(since[1:3]) if len(since) >= 3 else "") +
                 (f", {d['restarts']} restarts" if d.get("restarts") not in (None, "", "0") else ""))
        st, text = forger.signing_state(d)
        v, s = self.fstat["signing"]
        label, col = {"ok": ("Present", C["ok"]), "first": ("Waiting 1st block", C["warn"]),
                      "drop": ("Written", C["warn"]), "missing": ("No record", C["brick"])}[st]
        v.config(text=label, foreground=col)
        age = d.get("record_age")
        s.config(text=text + (f" Last write {age // 60} min ago." if age is not None else ""))
        v, s = self.fstat["link"]
        lk = d.get("link") or "?"
        v.config(text=lk.capitalize(), foreground=C["ok"] if lk == "up" else C["brick"])
        s.config(text=(d.get("relays") or "").strip("[]").replace('"', ""))
        v, s = self.fstat["validator"]
        addr = d.get("validator") or ""
        v.config(text=(addr[:10] + "..." + addr[-4:]) if addr else "-", foreground=C["ink"])
        s.config(text=(f"{d.get('forged')} blocks in 24 h" if d.get("forged") else "no block in the log for 24 h")
                 + (f"\nlast refusal: {d['refuse'][:90]}" if d.get("refuse") else ""))
        v, s = self.fstat["version"]
        v.config(text=self.installed or "?", foreground=C["ink"])
        s.config(text=(f"latest {self.latest['version']}" if self.latest else ""))
        v, s = self.fstat["server"]
        warn = d.get("reboot") == "yes" or (d.get("disk") or "0").isdigit() and int(d.get("disk") or 0) >= 85
        v.config(text="Reboot needed" if d.get("reboot") == "yes" else f"Disk {d.get('disk')}%",
                 foreground=C["warn"] if warn else C["ink"])
        s.config(text=f"RAM {d.get('mem', '').replace(' of ', ' / ')}" +
                 ("" if d.get("ntp") == "yes" else "\nclock not synchronized"))
        self._show_alert_stat()
        self._refresh_buttons()

    def _f_autodrop(self):
        self.cfg["alerts"]["auto_drop"] = self.v_autodrop.get()
        ops.save_config(self.cfg)

    def _forger_profile(self):
        n = self._current_node()
        if not n or watch.role(n) != "forger":
            raise RuntimeError("Save this forger first (Save node) so the tool knows its relay.")
        return n

    def _relay_of(self, n):
        rel = next((x for x in self.cfg["nodes"] if watch.node_name(x) == n.get("relay")), None)
        if not rel:
            raise RuntimeError("This forger has no saved relay. Set the relay up (or save it) first.")
        return rel

    def f_restart(self):
        if messagebox.askyesno("Restart forger", "Restart the forger now?\n\nDo it right after one of your "
                               "blocks, well before the next slot.", parent=self):
            self.task(self._t_script, "Restarting forger", forger.FORGER_RESTART)

    def f_doctor(self):
        addr = (getattr(self, "last_fstatus", None) or {}).get("validator") or ""
        if not addr:
            n = self._current_node() or {}
            addr = n.get("address", "")
        if not addr:
            self.log("!! No validator in validators.json yet. Run Refresh status.", "bad")
            return
        self.task(self._t_script, "Doctor", forger.FORGER_DOCTOR.format(addr=addr))

    def f_fix_first(self):
        d = getattr(self, "last_fstatus", None) or {}
        addr = d.get("validator") or (self._current_node() or {}).get("address", "")
        if not forger.ADDR_RE.match(addr or ""):
            messagebox.showwarning("Fix first start", "No validator address in validators.json. Run Refresh "
                                   "status, or set the forger up with this tool.", parent=self)
            return
        if not messagebox.askyesno(
                "Fix first start",
                f"Reinstall the forger unit with --never-signed {addr}?\n\n"
                "Only for a validator that has NEVER signed a block on this chain. heartwood checks it: the "
                "relay must be synced and show no block for the validator, or the forger refuses.\n\n"
                "If it did sign before and the record was lost, do not use this: follow 'Signed before and "
                "lost the record' in the docs.\n\nThe flag is removed again after the first block.",
                icon="warning", parent=self):
            return
        self.task(self._t_script, "Installing the forger with --never-signed", forger.reinstall_unit_script(addr))

    def f_drop(self):
        self.task(lambda f: (self._t_script(f, forger.DROP_NEVER_SIGNED), self._t_status(f)),
                  "Removing --never-signed")

    def f_blocks(self):
        addr = (getattr(self, "last_fstatus", None) or {}).get("validator") or \
            (self._current_node() or {}).get("address", "")
        try:
            rn = self._relay_of(self._forger_profile())
        except RuntimeError:
            rn = None
        self.task(lambda f: self._t_blocks(f, rn, addr), "Blocks of the last 7 days")

    def _t_blocks(self, fields, rn, addr):
        import json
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

    def f_open_relay(self):
        try:
            rel = self._relay_of(self._forger_profile())
        except RuntimeError as e:
            messagebox.showinfo("Relay", str(e), parent=self)
            return
        self.open_node(watch.node_name(rel))

    def f_upgrade(self):
        rel = self.latest
        try:
            fn = self._forger_profile()
            rn = self._relay_of(fn)
        except RuntimeError as e:
            messagebox.showwarning("Upgrade", str(e), parent=self)
            return
        if not rel or not messagebox.askyesno(
                "Upgrade relay and forger",
                f"Upgrade both hosts to {rel['tag']} in the documented order?\n\n"
                f"1. stop the forger on {fn['host']}\n2. heartwood update --restart on the relay {rn['host']} "
                "(signature check, rollback if it fails)\n3. wait until the relay is synced\n"
                "4. heartwood update --no-restart on the forger\n5. start the forger\n\n"
                "Read the release notes first.", parent=self):
            return
        self.task(lambda f: self._t_pair_upgrade(f, fn, rn, rel["tag"]), f"Upgrading relay + forger to {rel['tag']}")

    def _t_pair_upgrade(self, fields, fn, rn, tag):
        if not re.fullmatch(r"v?[0-9A-Za-z.\-]+", tag):
            raise ValueError("Unexpected release tag " + tag)
        fnode = self._ensure_node(fields)
        self.log(">> 1/5 Stopping the forger", "me")
        rc, _ = fnode.run(forger.FORGER_STOP, on_line=self.log)
        rnode = ops.Node(rn["host"], rn["port"], rn["user"], rn.get("key") or self.cfg["key"]).connect()
        try:
            self.log(f">> 2/5 Updating the relay {rn['host']}", "me")
            rc, _ = rnode.run(ops.BUILTIN_ASIDE + f"heartwood update --network testnet --to {tag} --yes --restart"
                              " || { RC=$?; restore_aside; exit $RC; }", on_line=self.log)
            if rc != 0:
                rnode.run(ops.RELAY_JOURNAL, on_line=self.log)
                self.log("!! The relay update failed (heartwood rolled it back if it could). The forger stays "
                         "stopped: fix the relay, then Start the forger from its page.", "bad")
                return
            self.log(">> 3/5 Waiting for the relay to sync", "me")
            for _ in range(90):
                d = ops.parse_status(rnode.run(ops.STATUS)[1])
                if d.get("synced"):
                    self.log(f"   relay synced at height {d.get('height')}", "ok")
                    break
                time.sleep(10)
            else:
                self.log("!! The relay is not synced after 15 minutes. The forger stays stopped.", "bad")
                return
        finally:
            rnode.close()
        self.log(">> 4/5 Updating the forger", "me")
        rc, _ = fnode.run(ops.BUILTIN_ASIDE + f"heartwood update --network testnet --to {tag} --yes --no-restart"
                          " || { RC=$?; restore_aside; exit $RC; }", on_line=self.log)
        if rc != 0:
            self.log("!! The forger update failed; it stays stopped. Check the output above.", "bad")
            return
        self.log(">> 5/5 Starting the forger", "me")
        fnode.run(forger.FORGER_START, on_line=self.log)
        self._t_status(fields)

    # ------------------------------------------------------------ passwords
    def change_user_password(self):
        try:
            host, port, user = self._conn_fields()
        except ValueError as e:
            messagebox.showwarning("IceRoot Node Tool", str(e), parent=self)
            return
        vals = self._ask_secrets(
            f"Password of {user}@{host}",
            f"Changes the login and sudo password of {user} on this server.\n"
            f"At least {forger.MIN_USER_PASSWORD} characters. Save it in your password manager.\n"
            "The tool does not store it.",
            ["Current password", "New password", "Repeat new password"], forger.MIN_USER_PASSWORD)
        if not vals:
            return
        cur, new, _ = vals
        try:
            script = ops.with_password(forger.user_password_script(user, new), cur)
        except ValueError as e:
            messagebox.showwarning("Change password", str(e), parent=self)
            return
        self.task(self._t_script, f"Changing the password of {user}", script)

    def _key_pair(self):
        """(forger profile or None, relay profile or None) for the node on screen."""
        n = self._current_node()
        if not n:
            raise RuntimeError("Save this node first (Save node) so the tool knows its forger or relay.")
        if watch.role(n) == "forger":
            try:
                return n, self._relay_of(n)
            except RuntimeError:
                return n, None
        name = watch.node_name(n)
        fn = next((x for x in self.cfg["nodes"] if watch.role(x) == "forger" and x.get("relay") == name), None)
        return fn, n

    def change_key_passphrase(self):
        try:
            fn, rn = self._key_pair()
        except RuntimeError as e:
            messagebox.showinfo("Key passphrase", str(e), parent=self)
            return
        hosts = []
        if fn:
            hosts.append(f"forger {fn['host']}: the consensus key (validators.json) and ~/heartwood-forger.pass")
        if rn:
            hosts.append(f"relay {rn['host']}: the registered node key and ~/heartwood-node.pass "
                         "(skipped if the relay still uses the tool's own node key)")
        vals = self._ask_secrets(
            "Change key passphrase",
            "Seals the validator key files under one new passphrase:\n\n- " + "\n- ".join(hosts) +
            "\n\nThe keys stay the same; nothing restarts. Each file is opened with the new passphrase\n"
            "before the old passphrase file is replaced. The copies in iceroot-validator-keys on this PC\n"
            "keep the old passphrase: keep both passphrases with those files.\n\n"
            f"At least {forger.MIN_KEY_PASSPHRASE} characters. The tool does not store it.",
            ["New passphrase", "Repeat new passphrase"], forger.MIN_KEY_PASSPHRASE)
        if not vals:
            return
        new = vals[0]
        if "\n" in new or "\r" in new:
            return
        self.task(lambda f: self._t_key_passphrase(f, fn, rn, new), "Changing the key passphrase")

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

    def _ask_secrets(self, title, text, labels, minlen):
        d = tk.Toplevel(self)
        d.title(title)
        d.configure(bg=C["panel"], padx=18, pady=14)
        d.transient(self)
        d.resizable(False, False)
        ttk.Label(d, text=text, style="Panel.TLabel", justify="left").pack(anchor="w")
        vs = []
        for lab in labels:
            ttk.Label(d, text=lab, style="Panel.TLabel").pack(anchor="w", pady=(10, 0))
            v = tk.StringVar()
            e = ttk.Entry(d, textvariable=v, show="•", width=40)
            e.pack(anchor="w", pady=(2, 0))
            vs.append((v, e))
        err = ttk.Label(d, text="", style="Panel.TLabel", foreground=C["brick"])
        err.pack(anchor="w", pady=(8, 0))
        res = {"v": None}

        def ok(_e=None):
            got = [v.get() for v, _ in vs]
            if any("\n" in x or "\r" in x for x in got):
                err.config(text="No line breaks, please."); return
            if len(got[-1]) < minlen:
                err.config(text=f"The new one needs at least {minlen} characters."); return
            if got[-1] != got[-2]:
                err.config(text="The two new entries are not the same."); return
            if len(got) > 2 and not got[0]:
                err.config(text="Fill in the current password."); return
            res["v"] = got
            d.destroy()
        f = ttk.Frame(d, style="Panel.TFrame")
        f.pack(fill="x", pady=(8, 0))
        ttk.Button(f, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(f, text="Change", style="Accent.TButton", command=ok).pack(side="right", padx=6)
        d.bind("<Return>", ok)
        d.bind("<Escape>", lambda _e: d.destroy())
        vs[0][1].focus_set()
        d.grab_set()
        self.wait_window(d)
        return res["v"]

    def _show_latest(self):
        v, s = self.stat["latest"]
        if not self.latest:
            v.config(text="-", foreground=C["ink"]); s.config(text="Check for upgrade")
            return
        newer = self.installed and ops.is_newer(self.latest["version"], self.installed)
        v.config(text=self.latest["version"], foreground=C["brick"] if newer else C["ok"])
        s.config(text=("upgrade available" if newer else "up to date") +
                 (f"\n{self.latest['published']}" if self.latest.get("published") else ""))
        self._refresh_buttons()

    def _t_script(self, fields, script, label=None):
        n = self._ensure_node(fields)
        rc, _ = n.run(script, on_line=self.log)
        self.log(f">> finished (exit {rc})", "ok" if rc == 0 else "bad")
        return rc

    def _t_check_upgrade(self, fields):
        if self.installed is None:
            self._t_status(fields)
        rel = ops.latest_release()
        self.latest = rel
        if not rel:
            self.log("!! No testnet release with a Linux build found on GitHub.", "bad")
        else:
            newer = self.installed and ops.is_newer(rel["version"], self.installed)
            self.log(f">> Installed: {self.installed or 'unknown'}   Latest: {rel['tag']} "
                     f"({rel['published']})", "me")
            self.log(">> Upgrade available. Read the release notes, then press Upgrade." if newer
                     else ">> You are on the latest release.", "warn" if newer else "ok")
        self.ui(self._show_latest)

    def _t_logs(self, fields, stop):
        n = self._ensure_node(fields)
        self.ui(self._done)  # logs run in the background; other buttons stay usable
        rc, _ = n.run(forger.FORGER_LOGS if self.role() == "forger" else ops.LOGS, on_line=self.log, stop=stop)
        self.log(">> live logs stopped", "dim")

    # ------------------------------------------------------------ button handlers
    def setup_key(self):
        try:
            host, port, user = self._conn_fields()
        except ValueError as e:
            messagebox.showwarning("IceRoot Node Tool", str(e), parent=self)
            return
        key, pub, created = ops.ensure_key(self.cfg["key"])
        self._key_label()
        if created:
            self.log(f">> Created SSH key {key}", "ok")
        pw = self._ask_password(f"Password for {user}@{host}",
                                f"Enter the password of {user} on the VPS once.\nThe tool adds its key "
                                "to the server and does not store the password.")
        if pw is None:
            return

        def t(fields):
            try:
                ops.install_key_with_password(host, port, user, pw, pub)
            except ops.UnknownHost:
                raise
            self.log(">> Key installed. From now on the tool and the SSH terminal log in without a password.", "ok")
            self._t_status(fields)
        self.task(t, "Setting up key login")

    def _ask_password(self, title, text):
        d = tk.Toplevel(self)
        d.title(title)
        d.configure(bg=C["panel"], padx=18, pady=14)
        d.transient(self)
        d.resizable(False, False)
        ttk.Label(d, text=text, style="Panel.TLabel", justify="left").pack(anchor="w")
        v = tk.StringVar()
        e = ttk.Entry(d, textvariable=v, show="•", width=36)
        e.pack(anchor="w", pady=10)
        res = {"pw": None}

        def ok(_e=None):
            res["pw"] = v.get()
            d.destroy()
        f = ttk.Frame(d, style="Panel.TFrame")
        f.pack(fill="x")
        ttk.Button(f, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(f, text="OK", style="Accent.TButton", command=ok).pack(side="right", padx=6)
        d.bind("<Return>", ok)
        d.bind("<Escape>", lambda _e: d.destroy())
        e.focus_set()
        d.grab_set()
        self.wait_window(d)
        return res["pw"] or None

    def open_terminal(self):
        try:
            host, port, user = self._conn_fields()
        except ValueError as e:
            messagebox.showwarning("IceRoot Node Tool", str(e), parent=self)
            return
        cmd = ops.ssh_command(host, port, user, self.cfg["key"])
        try:
            if ops.is_windows():
                if shutil.which("wt"):
                    subprocess.Popen(["wt", "new-tab", "--title", f"{user}@{host}"] + cmd)
                else:
                    subprocess.Popen(["cmd", "/c", "start", f"{user}@{host}", "cmd", "/k"] + cmd)
            else:
                term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
                subprocess.Popen([term, "--"] + cmd if term else cmd)
            self.log(">> Opened SSH terminal: " + " ".join(cmd), "dim")
        except Exception as e:  # noqa: BLE001
            self.log(f"!! Could not open a terminal: {e}", "bad")

    def toggle_logs(self):
        if self.stop_logs is not None:
            self.stop_logs.set()
            self.stop_logs = None
            self.b_logs_cur.config(text="Live logs")
            self._refresh_buttons()
            return
        self.stop_logs = threading.Event()
        self.b_logs_cur = self.b_flogs if self.role() == "forger" else self.b_logs
        self.b_logs_cur.config(text="Stop live logs")
        stop = self.stop_logs

        def t(fields):
            try:
                self._t_logs(fields, stop)
            finally:
                self.ui(self._logs_ended, stop)
        self.task(t, "Live logs")

    def _logs_ended(self, stop):
        if self.stop_logs is stop:
            self.stop_logs = None
            self.b_logs_cur.config(text="Live logs")
            self._refresh_buttons()

    def restart(self):
        if messagebox.askyesno("Restart relay", "Restart the relay service now?\n"
                               "It is offline for a few seconds.", parent=self):
            self.task(self._t_script, "Restarting relay", ops.RESTART)

    def _linked_forger(self):
        n = self._current_node()
        if not n:
            return None
        name = watch.node_name(n)
        return next((x for x in self.cfg["nodes"] if watch.role(x) == "forger" and x.get("relay") == name), None)

    def upgrade(self):
        rel = self.latest
        if not rel:
            return
        fn = self._linked_forger()
        if fn:
            if messagebox.askyesno("Upgrade heartwood", f"This relay drives the forger {watch.node_name(fn)}.\n\n"
                                   "Open the forger's page to upgrade both in the documented order (forger stops "
                                   "first, relay updates, forger updates and starts after the relay's sync)?",
                                   parent=self):
                self.open_node(watch.node_name(fn))
            return
        bk = self.v_backup.get()
        if not messagebox.askyesno(
                "Upgrade heartwood",
                f"Upgrade from {self.installed} to {rel['tag']}?\n\n"
                "Read the release notes first: they say if a database backup or extra steps are needed.\n\n"
                "On heartwood v0.1.0-testnet.3 and later the tool runs heartwood update: it checks the "
                "release signature, stops a forger on this host first, " + ("stops everything and backs up "
                "the database, " if bk else "") + "swaps the binary, waits for the relay's sync, starts the "
                "forger last, and rolls back if the relay does not start.\n\n"
                "On older versions it upgrades by hand once (GPG signature and checksum, same order), so that "
                "heartwood can update itself from then on.",
                parent=self):
            return
        self.cfg["backup_db"] = bk
        ops.save_config(self.cfg)
        script = ops.upgrade_script(rel["tag"], bk)

        def t(fields):
            self._t_script(fields, script)
            self._t_status(fields)
        self.task(t, f"Upgrading to {rel['tag']}")

    def open_notes(self):
        if self.latest and self.latest.get("url"):
            webbrowser.open(self.latest["url"])

    def update_ubuntu(self):
        pw = self._ask_password("sudo password", "Ubuntu updates need sudo.\nEnter the password of "
                                f"{self.v_user.get()} (not stored).\n\nThe update runs without prompts "
                                "and keeps your existing config files.")
        if pw:
            try:
                script = ops.with_password(ops.UPDATE_UBUNTU, pw)
            except ValueError as e:
                self.log("!! " + str(e), "bad")
                return
            self.task(lambda f: (self._t_script(f, script), self._t_status(f)), "Updating Ubuntu")

    def reboot(self):
        if not messagebox.askyesno("Reboot server", "Reboot the VPS now?\n\nThe relay is offline for about "
                                   "a minute and starts again on its own.", icon="warning", parent=self):
            return
        pw = self._ask_password("sudo password", "Rebooting needs sudo. Enter the password (not stored).")
        if pw:
            script = ops.with_password(ops.REBOOT, pw)

            def t(fields):
                try:
                    self._t_script(fields, script)
                except Exception:  # noqa: BLE001  connection drops during reboot
                    pass
                if self.node:
                    self.node.close()
                self.log(">> Reboot sent. Press Connect in about a minute.", "warn")
            self.task(t, "Rebooting")

    def install_health(self):
        def t(fields):
            n = self._ensure_node(fields)
            home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
            n.put_text(f"{home}/heartwood-health.sh", ops.health_script_text())
            n.run("grep -q 'alias health=' ~/.bashrc || "
                  "echo \"alias health='~/heartwood-health.sh'\" >> ~/.bashrc", env_pre=False)
            self.log(">> Health check installed as ~/heartwood-health.sh (type 'health' in the terminal)", "ok")
            self._t_script(fields, ops.HEALTH)
        self.task(t, "Installing health check")

    def download(self, what):
        if what == "node.key":
            remote, name, title = ".config/heartwood/testnet/node.key", "node.key", "Save node key"
        else:
            remote, name, title = "heartwood-node.pass", "heartwood-node.pass", "Save passphrase"
        local = filedialog.asksaveasfilename(parent=self, title=title, initialfile=name)
        if not local:
            return

        def t(fields):
            n = self._ensure_node(fields)
            home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
            n.get(f"{home}/{remote}", local)
            self.log(f">> Saved {name} to {local}", "ok")
            self.log("   Keep the node key and the passphrase in different places.", "warn")
        self.task(t, "Downloading " + name)

    def reset_db(self):
        d = tk.Toplevel(self)
        d.title("Reset database")
        d.configure(bg=C["panel"], padx=18, pady=14)
        d.transient(self)
        d.resizable(False, False)
        ttk.Label(d, text="Reset the node database?", style="H.TLabel").pack(anchor="w")
        ttk.Label(d, style="Panel.TLabel", justify="left", wraplength=420, text=(
            "This stops the relay, permanently deletes\n~/.local/share/heartwood/testnet/database\n"
            "and starts the relay again. The node then re-syncs the whole chain from the network.\n\n"
            "Your node key is not touched. Use this only if the database is corrupted or "
            "the release notes tell you to.\n\nType RESET to confirm:")).pack(anchor="w", pady=6)
        v = tk.StringVar()
        e = ttk.Entry(d, textvariable=v, width=20)
        e.pack(anchor="w")
        f = ttk.Frame(d, style="Panel.TFrame")
        f.pack(fill="x", pady=(12, 0))
        go = ttk.Button(f, text="Reset database", style="Danger.TButton",
                        command=lambda: (d.destroy(), self.task(self._t_script, "Resetting database",
                                                                ops.RESET_DB)))
        go.pack(side="right")
        ttk.Button(f, text="Cancel", command=d.destroy).pack(side="right", padx=6)
        go.state(["disabled"])
        v.trace_add("write", lambda *_: go.state(["!disabled"] if v.get() == "RESET" else ["disabled"]))
        d.bind("<Escape>", lambda _e: d.destroy())
        e.focus_set()
        d.grab_set()

    # ------------------------------------------------------------ home screen
    def _build_home(self, H):
        wrap = ttk.Frame(H, padding=(40, 34, 40, 10))
        wrap.pack(fill="both", expand=True)
        ttk.Label(wrap, text="IceRoot Node Tool", style="Big.TLabel").pack(anchor="w")
        ttk.Label(wrap, text="Set up and look after a heartwood testnet relay and forger, each on its own VPS.",
                  foreground=C["mute"], font=(FONT[0], 11)).pack(anchor="w", pady=(2, 18))
        row = ttk.Frame(wrap)
        row.pack(fill="x")
        for i in range(3):
            row.columnconfigure(i, weight=1, uniform="t")
        self._tile(row, 0, "setup", "Set up a relay node",
                   "Fresh Ubuntu 24.04 VPS to a running, verified relay: updates, user, firewall, "
                   "signed download, node key, service and health check. About 10 minutes.",
                   "Set up relay", lambda: self.open_setup("relay"))
        self._tile(row, 1, "forger", "Set up a forger node",
                   "A second VPS that holds the consensus key: private link to your relay, wallet key files "
                   "copied for you, first block with --never-signed handled. Needs a relay first.",
                   "Set up forger", lambda: self.open_setup("forger"))
        self._tile(row, 2, "validator", "Validator (optional)",
                   "Sync proof, the Discord application, seat, rank and attestation of your validator, "
                   "and next steps from relay to mainnet.",
                   "Open validator", lambda: self.show("validator"))
        dh = ttk.Frame(wrap)
        dh.pack(fill="x", pady=(22, 6))
        ttk.Label(dh, text="Deployed", font=(FONT[0], 14, "bold")).pack(side="left")
        ttk.Label(dh, text="  your nodes; open one to manage it", foreground=C["mute"]).pack(side="left", pady=(4, 0))
        lab = tk.Label(dh, text="+ Add an existing node", bg=C["bg"], fg=C["accent"], cursor="hand2",
                       font=(FONT[0], 10, "underline"))
        lab.pack(side="right")
        lab.bind("<Button-1>", lambda _e: self.open_node(None))
        self.deployed = ttk.Frame(wrap)
        self.deployed.pack(fill="x")
        self._render_deployed()
        self.l_last = ttk.Label(wrap, text="", foreground=C["mute"])
        self.l_last.pack(anchor="w", pady=(14, 0))

        uf = ttk.Frame(wrap)
        uf.pack(anchor="w", pady=(8, 0))
        self.l_update = ttk.Label(uf, text=f"IceRoot Node Tool {VERSION}", foreground=C["mute"])
        self.l_update.pack(side="left")
        self.b_update = ttk.Button(uf, text="Update now", style="Accent.TButton", command=self.update_tool)
        self.l_badge = tk.Label(uf, text=" NEW ", bg=C["brick"], fg="#fffffe", font=(FONT[0], 8, "bold"))
        self.l_check = tk.Label(uf, text="Check for updates", bg=C["bg"], fg=C["accent"], cursor="hand2",
                                font=(FONT[0], 9, "underline"))
        self.l_check.pack(side="left", padx=(14, 0))
        self.l_check.bind("<Button-1>", lambda _e: self._start_update_check(True))
        self.tool_rel = None
        if "--updated" in sys.argv:
            self.l_update.config(text=f"Updated to IceRoot Node Tool {VERSION}.", foreground=C["ok"])
            if not getattr(self, "_shown_whats_new", False):
                self._shown_whats_new = True
                self.after(600, self.whats_new)
        links = ttk.Frame(wrap)
        links.pack(side="bottom", anchor="w", pady=(0, 4))
        for text, url in (("IceRoot website", "https://iceroot.com/"),
                          ("IceRoot documentation", "https://docs.iceroot.com/"),
                          ("Official testnet node guide", "https://docs.iceroot.com/network/run-a-testnet-node/"),
                          ("Web guide", "https://zuizzi.github.io/iceroot-node-guide/"),
                          ("Tool page and updates", "https://zuizzi.github.io/iceroot-node-guide/tool/")):
            lab = tk.Label(links, text=text, bg=C["bg"], fg=C["accent"], cursor="hand2",
                           font=(FONT[0], 10, "underline"))
            lab.pack(side="left", padx=(0, 18))
            lab.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))

    def _tile(self, parent, col, kind, title, text, button, cmd):
        outer = tk.Frame(parent, bg=C["rule"], padx=1, pady=1, cursor="hand2")
        outer.grid(row=0, column=col, sticky="nsew", padx=(0, 0) if col == 2 else (0, 16))
        t = tk.Frame(outer, bg=C["panel"], padx=24, pady=22)
        t.pack(fill="both", expand=True)
        cv = tk.Canvas(t, width=56, height=56, bg=C["panel"], highlightthickness=0)
        cv.pack(anchor="w")
        if kind == "setup":
            cv.create_oval(4, 4, 52, 52, outline=C["accent"], width=3)
            cv.create_line(28, 16, 28, 40, fill=C["accent"], width=4)
            cv.create_line(16, 28, 40, 28, fill=C["accent"], width=4)
        elif kind == "forger":
            cv.create_rectangle(10, 22, 46, 50, outline=C["accent"], width=3)
            cv.create_arc(16, 4, 40, 36, start=0, extent=180, style="arc", outline=C["accent"], width=3)
            cv.create_oval(24, 30, 32, 38, fill=C["ok"], outline="")
        elif kind == "validator":
            cv.create_polygon(28, 4, 50, 12, 50, 28, 28, 52, 6, 28, 6, 12, outline=C["accent"], fill="", width=3)
            cv.create_line(17, 28, 25, 36, 39, 20, fill=C["ok"], width=4)
        else:
            cv.create_rectangle(4, 8, 52, 48, outline=C["accent"], width=3)
            cv.create_line(10, 32, 19, 32, 24, 18, 31, 40, 36, 28, 46, 28, fill=C["ok"], width=3)
        ttk.Label(t, text=title, style="TileT.TLabel").pack(anchor="w", pady=(14, 6))
        ttk.Label(t, text=text, style="TileD.TLabel", wraplength=300, justify="left").pack(anchor="w")
        b = ttk.Button(t, text=button, style="Accent.TButton", command=cmd)
        b.pack(anchor="w", pady=(18, 0))

        def enter(_e):
            outer.config(bg=C["accent"])

        def leave(_e):
            outer.config(bg=C["rule"])
        for w in (outer, t, cv):
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", lambda _e: cmd())

    def _render_deployed(self):
        """Cards for the saved nodes on the start screen: role, address, state; a click opens the node."""
        box = getattr(self, "deployed", None)
        if box is None or not box.winfo_exists():
            return
        for w in box.winfo_children():
            w.destroy()
        nodes = sorted(self.cfg["nodes"], key=lambda n: (watch.role(n) != "relay", watch.node_name(n)))
        if not nodes:
            ttk.Label(box, text="No nodes yet. Set up a relay first, then a forger that uses it.",
                      foreground=C["mute"]).pack(anchor="w")
            return
        cols = 4
        for i in range(cols):
            box.columnconfigure(i, weight=1, uniform="d")
        for i, n in enumerate(nodes[:12]):
            name, role = watch.node_name(n), watch.role(n)
            pr = self.node_problems.get(name)
            st = self.watcher.state.get(name, {}) if getattr(self, "watcher", None) else {}
            if pr:
                dot, line = C["brick"], watch.TITLES.get(next(iter(pr)), "Problem")
            elif pr is None:
                dot, line = C["faint"], "not checked yet" if self.cfg["alerts"].get("enabled") and n.get("watch") \
                    else "alerts off: open to check"
            else:
                dot, line = C["ok"], "all good"
            if role == "forger" and st.get("last") and not (pr and "record" in pr):
                line += " | " + {"ok": "record OK", "first": "waiting for 1st block", "drop": "1st block signed",
                                 "missing": "no signing record"}[forger.signing_state(st["last"])[0]]
            outer = tk.Frame(box, bg=C["rule"], padx=1, pady=1, cursor="hand2")
            outer.grid(row=i // cols, column=i % cols, sticky="nsew", padx=(0, 10), pady=(0, 10))
            card = tk.Frame(outer, bg=C["panel"], padx=14, pady=10)
            card.pack(fill="both", expand=True)
            top = tk.Frame(card, bg=C["panel"])
            top.pack(fill="x")
            tk.Label(top, text=" FORGER " if role == "forger" else " RELAY ", bg=C["accent"] if role == "relay"
                     else C["ok"], fg=C["onaccent"], font=(FONT[0], 7, "bold")).pack(side="left")
            cv = tk.Canvas(top, width=12, height=12, bg=C["panel"], highlightthickness=0)
            cv.create_oval(2, 2, 11, 11, fill=dot, outline="")
            cv.pack(side="right")
            tk.Label(card, text=name, bg=C["panel"], fg=C["ink"], font=(FONT[0], 10, "bold"),
                     anchor="w").pack(fill="x", pady=(6, 0))
            sub = f"uses {n['relay']}" if role == "forger" and n.get("relay") else f"{n['host']}:{n['port']}"
            tk.Label(card, text=sub, bg=C["panel"], fg=C["mute"], font=(FONT[0], 8), anchor="w").pack(fill="x")
            tk.Label(card, text=line, bg=C["panel"], fg=C["brick"] if pr else C["mute"], font=(FONT[0], 8),
                     anchor="w", wraplength=220, justify="left").pack(fill="x")

            def enter(_e, o=outer):
                o.config(bg=C["accent"])

            def leave(_e, o=outer):
                o.config(bg=C["rule"])
            for w in [outer, card, top, cv] + list(card.winfo_children()) + list(top.winfo_children()):
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)
                w.bind("<Button-1>", lambda _e, nm=name: self.open_node(nm))

    UPDATE_EVERY = 3 * 3600  # seconds between automatic checks while the tool runs

    def _auto_update_check(self):
        """Check GitHub for a new tool version now and then every UPDATE_EVERY seconds."""
        self._start_update_check()
        self.after(self.UPDATE_EVERY * 1000, self._auto_update_check)

    def _start_update_check(self, manual=False):
        self._last_upd_check = time.time()
        threading.Thread(target=self._t_tool_update, args=(manual,), daemon=True).start()

    def _t_tool_update(self, manual=False):
        try:
            rel = upd.latest()
        except Exception as e:  # noqa: BLE001  offline or no release
            if manual:
                msg = f"Could not reach GitHub: {e}"
                self.ui(lambda: self.l_update.config(text=msg, foreground=C["warn"]))
            return
        if rel["version"] and upd.is_newer(rel["version"], VERSION):
            self.ui(self._show_tool_update, rel)
        elif manual:
            self.ui(lambda: self.l_update.config(text=f"You have the latest version ({VERSION}).",
                                                 foreground=C["ok"]))

    def _show_tool_update(self, rel):
        self.tool_rel = rel
        kind = upd.install_type()
        self.l_update.config(text=f"Version {rel['version']} is available (you have {VERSION}).",
                             foreground=C["brick"])
        self.b_update.config(text="Update now" if kind == "installed" else "Open download page")
        self.b_update.pack(side="left", padx=(12, 0), before=self.l_check)
        self.l_badge.pack(side="left", padx=(6, 0), before=self.l_check)
        self.l_foot_update.config(text=f"\u25cf Update {rel['version']} available")
        self.l_foot_update.pack(side="left", padx=(14, 0))
        if self.tray is not None:
            try:
                self.tray.update_menu()
            except Exception:  # noqa: BLE001
                pass
        if self.tray is not None and getattr(self, "_told_update", None) != rel["version"]:
            self._told_update = rel["version"]
            try:
                self.tray.notify(f"Version {rel['version']} is available. Open the tool to update.",
                                 "IceRoot Node Tool update")
            except Exception:  # noqa: BLE001
                pass

    def update_tool(self):
        rel = self.tool_rel
        if not rel:
            return
        if upd.install_type() != "installed":
            webbrowser.open(upd.PAGE)
            return
        if self.setup_running:
            messagebox.showinfo("Update", "Finish the node setup first.", parent=self)
            return
        if not messagebox.askyesno(
                "Update IceRoot Node Tool",
                f"Update to version {rel['version']}?\n\nThe tool downloads the installer from GitHub, checks its "
                "SHA-256, closes, installs the new version and opens again. Your nodes keep running on their "
                "servers; settings, saved nodes, history and keys are kept.", parent=self):
            return
        self.b_update.state(["disabled"])

        def prog(got, total):
            pct = f"{got * 100 // total}%" if total else f"{got // 1048576} MB"
            self.ui(lambda: self.l_update.config(text=f"Downloading version {rel['version']}... {pct}",
                                                 foreground=C["mute"]))

        def run():
            try:
                setup = upd.fetch_installer(rel, prog)
            except Exception as e:  # noqa: BLE001
                msg = f"Update failed: {e}"
                self.ui(lambda: (self.l_update.config(text=msg, foreground=C["brick"]),
                                 self.b_update.state(["!disabled"])))
                return
            self.ui(self._launch_update, setup)
        threading.Thread(target=run, daemon=True).start()

    def _launch_update(self, setup):
        self.l_update.config(text="Checksum OK. Installing; the tool opens again in a moment.", foreground=C["ok"])
        self.update()
        try:
            upd.run_installer(setup)
        except OSError as e:
            self.l_update.config(text=f"Could not start the installer: {e}", foreground=C["brick"])
            self.b_update.state(["!disabled"])
            return
        self.after(800, self._quit_all)

    # ------------------------------------------------------------ setup screen
    def _build_setup(self, S):
        top = ttk.Frame(S, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        self.b_setup_back = ttk.Button(top, text="< Start", style="Back.TButton", command=lambda: self.show("home"))
        self.b_setup_back.pack(side="left", padx=(0, 12), pady=(4, 0))
        self.l_stitle = ttk.Label(top, text="Set up a relay node", style="Title.TLabel")
        self.l_stitle.pack(side="left")
        self.setup_role = "relay"
        self.b_srole = {}
        for role, text in (("forger", "Forger node"), ("relay", "Relay node")):
            b = ttk.Button(top, text=text, style="Back.TButton", command=lambda r=role: self.open_setup(r))
            b.pack(side="right", padx=(6, 0), pady=(4, 0))
            self.b_srole[role] = b
        body = ttk.Frame(S, padding=(16, 4, 16, 0))
        body.pack(fill="both", expand=True)

        form = ttk.Frame(body, style="Panel.TFrame", padding=14)
        form.pack(side="left", fill="y")
        self.sv = {k: tk.StringVar() for k in ("host", "port", "admin", "rootpw", "adminkey", "user", "pw1", "pw2")}
        self.sv["port"].set("22")
        self.sv["admin"].set("root")
        self.sv["host"].set(self.cfg.get("host", ""))
        self.s_entries = []

        def field(label, key, show=None, hint=None, width=30):
            ttk.Label(form, text=label, style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
            e = ttk.Entry(form, textvariable=self.sv[key], show=show or "", width=width)
            e.pack(anchor="w")
            self.s_entries.append(e)
            if hint:
                ttk.Label(form, text=hint, style="Hint.TLabel", wraplength=270, justify="left").pack(anchor="w")
        ttk.Label(form, text="Your fresh VPS", style="H.TLabel").pack(anchor="w")
        field("VPS IP / host", "host")
        r = ttk.Frame(form, style="Panel.TFrame")
        r.pack(anchor="w", fill="x")
        for col, (lab, key, w) in enumerate((("SSH port", "port", 7), ("Admin login", "admin", 14))):
            ttk.Label(r, text=lab, style="Mute.TLabel").grid(row=0, column=col, sticky="w", pady=(6, 1))
            e = ttk.Entry(r, textvariable=self.sv[key], width=w)
            e.grid(row=1, column=col, sticky="w", padx=(0, 10))
            self.s_entries.append(e)
        ttk.Label(form, text="root on most providers; ubuntu on AWS, Oracle and some others.",
                  style="Hint.TLabel").pack(anchor="w")
        field("Admin password", "rootpw", show="•",
              hint="From your VPS provider. Used during setup only, not stored.")
        kr = ttk.Frame(form, style="Panel.TFrame")
        kr.pack(anchor="w", fill="x")
        ttk.Label(kr, text="Admin key file (optional)", style="Mute.TLabel").grid(row=0, column=0, sticky="w", pady=(6, 1))
        ke = ttk.Entry(kr, textvariable=self.sv["adminkey"], width=22)
        ke.grid(row=1, column=0, sticky="w")
        self.s_entries.append(ke)
        kb = ttk.Button(kr, text="Browse...", style="Back.TButton", command=lambda: self.sv["adminkey"].set(
            filedialog.askopenfilename(parent=self, title="Provider key file (.pem or OpenSSH key)") or
            self.sv["adminkey"].get()))
        kb.grid(row=1, column=1, padx=(6, 0))
        ttk.Label(form, text="New user for the node", style="H.TLabel").pack(anchor="w", pady=(14, 0))
        field("Username", "user")
        field("Password", "pw1", show="•",
              hint="At least 8 characters. For sudo and for logging in from Termius. Save it in your password manager.")
        field("Repeat password", "pw2", show="•")
        self.v_harden = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="Key login only after setup", variable=self.v_harden).pack(anchor="w", pady=(14, 0))
        ttk.Label(form, text="Turns off SSH password logins (safer). Termius then needs the tool's key, "
                  "or use your provider's console.", style="Hint.TLabel", wraplength=270,
                  justify="left").pack(anchor="w")
        # forger: relay, link, validator and the wallet's key files
        ff = ttk.Frame(body, style="Panel.TFrame", padding=14)
        self.fform = ff
        self.fv = {k: tk.StringVar() for k in ("relay", "relaypw", "address", "ckey", "nkey", "kpass")}
        self.fv["address"].set((self.cfg.get("validator") or {}).get("address", ""))
        self.v_link = tk.StringVar(value="wireguard")
        ttk.Label(ff, text="Relay and link", style="H.TLabel").pack(anchor="w")
        ttk.Label(ff, text="Relay this forger uses", style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
        self.cb_frelay = ttk.Combobox(ff, textvariable=self.fv["relay"], state="readonly", width=30)
        self.cb_frelay.pack(anchor="w")
        ttk.Label(ff, text="A deployed relay (set it up first). It must be synced.", style="Hint.TLabel",
                  wraplength=270, justify="left").pack(anchor="w")
        for val, text in (("wireguard", "Private WireGuard tunnel (recommended)"),
                          ("public", "Public addresses, no tunnel")):
            ttk.Radiobutton(ff, text=text, value=val, variable=self.v_link,
                            command=self._f_link_changed).pack(anchor="w", pady=(4, 0))
        ttk.Label(ff, text="Relay user's password (sudo)", style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
        self.e_relaypw = ttk.Entry(ff, textvariable=self.fv["relaypw"], show="•", width=30)
        self.e_relaypw.pack(anchor="w")
        ttk.Label(ff, text="For the tunnel and its firewall rule on the relay. Not stored.", style="Hint.TLabel",
                  wraplength=270, justify="left").pack(anchor="w")
        ttk.Label(ff, text="Validator", style="H.TLabel").pack(anchor="w", pady=(14, 0))
        ttk.Label(ff, text="Validator account address", style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
        ttk.Entry(ff, textvariable=self.fv["address"], width=34).pack(anchor="w")

        def filefield(label, key, hint):
            ttk.Label(ff, text=label, style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
            r = ttk.Frame(ff, style="Panel.TFrame")
            r.pack(anchor="w", fill="x")
            ttk.Entry(r, textvariable=self.fv[key], width=24).pack(side="left")
            wallet_dir = Path.home() / "iceroot-validator-keys"   # where the Desktop Wallet saves them
            ttk.Button(r, text="Browse...", style="Back.TButton", command=lambda: self.fv[key].set(
                filedialog.askopenfilename(parent=self, title=label, filetypes=[("Key files", "*.key"),
                                                                                ("All files", "*.*")],
                                           initialdir=str(wallet_dir) if wallet_dir.is_dir() else None)
                or self.fv[key].get())).pack(side="left", padx=(6, 0))
            ttk.Label(ff, text=hint, style="Hint.TLabel", wraplength=270, justify="left").pack(anchor="w")
        filefield("Consensus key file", "ckey", "<name>-consensus.key, saved by the Desktop Wallet at "
                  "registration in %USERPROFILE%\\iceroot-validator-keys. Copied to the forger only.")
        filefield("Node key file (optional)", "nkey", "<name>-node.key from the wallet. Copied to the relay, "
                  "which then presents the registered node key.")
        ttk.Label(ff, text="Key file passphrase", style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
        ttk.Entry(ff, textvariable=self.fv["kpass"], show="•", width=30).pack(anchor="w")
        ttk.Label(ff, text="The passphrase you gave the wallet for the key files. Saved on the forger as "
                  "~/heartwood-forger.pass (mode 600) for the service.", style="Hint.TLabel", wraplength=270,
                  justify="left").pack(anchor="w")
        self.f_entries = [w for w in ff.winfo_children() if isinstance(w, (ttk.Entry, ttk.Combobox))]

        mid = ttk.Frame(body, style="Panel.TFrame", padding=(14, 12))
        self.smid = mid
        mid.pack(side="left", fill="y", padx=(10, 0))
        self.b_sstart = ttk.Button(mid, text="Start setup", style="Accent.TButton", command=self.start_setup, width=24)
        self.b_sstart.pack(anchor="w")
        bf = ttk.Frame(mid, style="Panel.TFrame")
        bf.pack(anchor="w", pady=(6, 0))
        self.b_sretry = ttk.Button(bf, text="Retry failed step", command=self.retry_setup)
        self.b_sretry.pack(side="left")
        self.b_sstop = ttk.Button(bf, text="Stop", command=self.stop_setup)
        self.b_sstop.pack(side="left", padx=(6, 0))
        ttk.Label(mid, text="Steps", style="H.TLabel").pack(anchor="w", pady=(14, 6))
        self.step_rows = []
        rn = [t for _i, t, _f in setup.Setup({"harden": True}, None, None, None).steps]
        fnames = [t for _i, t, _f in forger.ForgerSetup({"harden": True, "node_key": "x"}, None, None, None).steps]
        names = rn + [""] * max(0, len(fnames) - len(rn))
        for i, name in enumerate(names):
            f = ttk.Frame(mid, style="Panel.TFrame")
            f.pack(anchor="w", fill="x")
            ic = tk.Label(f, text="○", bg=C["panel"], fg=C["faint"], width=2, font=(FONT[0], 11))
            ic.pack(side="left")
            lb = tk.Label(f, text=name, bg=C["panel"], fg=C["mute"], font=FONT, anchor="w")
            lb.pack(side="left")
            self.step_rows.append((f, ic, lb))
        self.l_result = ttk.Label(mid, text="", style="Panel.TLabel", wraplength=250, justify="left")
        self.l_result.pack(anchor="w", pady=(12, 4))
        self.s_after = []
        af = ttk.Frame(mid, style="Panel.TFrame")
        af.pack(anchor="w")
        for i, (text, cmd) in enumerate((("Save node key...", lambda: self.setup_download("node.key")),
                                         ("Save passphrase...", lambda: self.setup_download("pass")),
                                         ("Save report...", self.save_report),
                                         ("Open node page", self.setup_to_monitor))):
            b = ttk.Button(af, text=text, width=15, command=cmd,
                           style="Accent.TButton" if text == "Open node page" else "TButton")
            b.grid(row=i // 2, column=i % 2, sticky="w", pady=2, padx=(0, 6) if i % 2 == 0 else 0)
            self.s_after.append(b)

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self.l_stask = ttk.Label(right, text="Fill in the form and press Start setup.", foreground=C["mute"],
                                 wraplength=360, justify="left")
        self.l_stask.pack(anchor="w")
        self.sout = tk.Text(right, bg=C["term"], fg=C["termink"], font=MONO, relief="flat", wrap="word",
                            padx=10, pady=8)
        sb = ttk.Scrollbar(right, command=self.sout.yview)
        self.sout.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", pady=(6, 0))
        self.sout.pack(fill="both", expand=True, pady=(6, 0))
        for tag, col in (("ok", C["t_ok"]), ("bad", C["t_bad"]), ("warn", C["t_warn"]), ("me", C["t_me"]),
                         ("dim", C["t_dim"])):
            self.sout.tag_configure(tag, foreground=col)
        self._setup_buttons()

    def open_setup(self, role):
        if self.setup_running:
            self.show("setup")
            return
        self.setup_role = role
        if not self.engine:
            self._restore_draft(role)
        self.l_stitle.config(text="Set up a forger node" if role == "forger" else "Set up a relay node")
        relays = [watch.node_name(n) for n in self.cfg["nodes"] if watch.role(n) == "relay"]
        self.cb_frelay["values"] = relays
        if relays and self.fv["relay"].get() not in relays:
            self.fv["relay"].set(relays[0])
        if role == "forger":
            self.fform.pack(side="left", fill="y", padx=(10, 0), before=self.smid)
            if self.sv["host"].get() in {n["host"] for n in self.cfg["nodes"] if watch.role(n) == "relay"}:
                self.sv["host"].set("")
            w = min(max(self.winfo_width(), 1500), self.winfo_screenwidth() - 40)
            h = min(max(self.winfo_height(), 830), self.winfo_screenheight() - 80)
            if (w, h) != (self.winfo_width(), self.winfo_height()):
                self.geometry(f"{w}x{h}")
        else:
            self.fform.pack_forget()
        eng = forger.ForgerSetup if role == "forger" else setup.Setup
        names = [t for _i, t, _f in eng({"harden": self.v_harden.get(), "link": self.v_link.get(),
                                          "node_key": self.fv["nkey"].get()}, None, None, None).steps]
        if not (self.engine and isinstance(self.engine, eng)):
            for i, (f, ic, lb) in enumerate(self.step_rows):
                if i < len(names):
                    lb.config(text=names[i])
                    f.pack(anchor="w", fill="x", before=self.l_result)
                    self._step_state(i, "todo")
                else:
                    f.pack_forget()
        self.l_stask.config(text=("Fill in the forger VPS and its relay, then press Start setup." if role == "forger"
                                  else "Fill in the form and press Start setup.") if not self.engine else
                            self.l_stask.cget("text"))
        self._f_link_changed()
        self._setup_buttons()
        self.show("setup")
        if role == "forger" and not relays:
            messagebox.showinfo("Set up a forger node", "A forger needs a relay. Set up a relay node first, or "
                                "add your existing relay under Deployed > Add an existing node.", parent=self)

    # ------------------------------------------------------------ unfinished setup (draft)
    def _draft_vars(self):
        return ({k: v for k, v in self.sv.items()}, {k: v for k, v in self.fv.items()})

    def _watch_draft(self):
        sv, fv = self._draft_vars()
        for v in list(sv.values()) + list(fv.values()) + [self.v_harden, self.v_link]:
            v.trace_add("write", lambda *_a: self._draft_soon())

    def _draft_soon(self):
        if self.draft_restoring or not self.setup_role:
            return
        if self.draft_job:
            self.after_cancel(self.draft_job)
        self.draft_job = self.after(800, self._save_draft)

    def _save_draft(self):
        self.draft_job = None
        if not self.setup_role:
            return
        sv, fv = self._draft_vars()
        fields = {k: v.get() for k, v in sv.items() if k not in draft.SECRET_KEYS}
        if self.setup_role == "forger":
            fields.update({"f_" + k: v.get() for k, v in fv.items() if k not in draft.SECRET_KEYS})
        fields.update(harden=bool(self.v_harden.get()), link=self.v_link.get())
        secrets = {k: v.get() for k, v in sv.items() if k in draft.SECRET_KEYS}
        if self.setup_role == "forger":
            secrets.update({k: v.get() for k, v in fv.items() if k in draft.SECRET_KEYS})
        if not (fields.get("host") or fields.get("user") or any(secrets.values())) and not self.draft_step:
            return
        try:
            draft.save(self.setup_role, fields, secrets, self.draft_step,
                       self.engine.result if self.engine else {})
        except OSError:
            pass

    def _offer_resume(self):
        d = draft.load()
        if not d or not d.get("step") or self.engine:
            return
        what = "forger" if d["role"] == "forger" else "relay"
        host = d["fields"].get("host") or "?"
        if messagebox.askyesno(
                "Unfinished setup",
                f"The {what} setup of {host} stopped at step {d['step'] + 1} ({d.get('saved')}).\n\n"
                "Open it again with everything you filled in, and continue from that step?", parent=self):
            self.open_setup(d["role"])
        else:
            if messagebox.askyesno("Unfinished setup", "Forget it? The form starts empty next time.", parent=self):
                draft.clear()

    def _restore_draft(self, role):
        d = draft.load()
        if not d or d["role"] != role:
            return
        f, sec = d["fields"], d.get("secrets") or {}
        sv, fv = self._draft_vars()
        self.draft_restoring = True
        try:
            for k, v in sv.items():
                if k in draft.SECRET_KEYS:
                    if sec.get(k):
                        v.set(sec[k])
                elif k in f:
                    v.set(f[k])
            if role == "forger":
                for k, v in fv.items():
                    if k in draft.SECRET_KEYS:
                        if sec.get(k):
                            v.set(sec[k])
                    elif "f_" + k in f:
                        v.set(f["f_" + k])
            self.v_harden.set(bool(f.get("harden")))
            if f.get("link") in ("wireguard", "public"):
                self.v_link.set(f["link"])
        finally:
            self.draft_restoring = False
        self.draft_step = int(d.get("step") or 0)
        if not self.draft_step:
            return
        cls = forger.ForgerSetup if role == "forger" else setup.Setup
        try:
            p = self._setup_params()
        except setup.SetupError:
            p = None
        if p is None:
            self.pending_draft = d   # Start setup continues from the saved step once the form is complete
            return
        eng = cls(p, self._slog, lambda i, st: self.ui(self._step_state, i, st), self._ask_trust_blocking)
        eng.result.update(d.get("result") or {})
        self.engine = eng
        n = min(self.draft_step, len(eng.steps))
        self.step_states = {i: ("ok" if i < n else "todo") for i in range(len(eng.steps))}
        for i, (fr, ic, lb) in enumerate(self.step_rows):
            if i < len(eng.steps):
                lb.config(text=eng.steps[i][1])
                fr.pack(anchor="w", fill="x", before=self.l_result)
                st = self.step_states[i]
                sym, col = ("✓", C["ok"]) if st == "ok" else ("○", C["faint"])
                ic.config(text=sym, fg=col)
                lb.config(fg=C["ink"] if st == "ok" else C["mute"], font=FONT)
            else:
                fr.pack_forget()
        self.setup_failed = n
        self.l_stask.config(text=f"Unfinished setup restored. Retry failed step continues with step {n + 1}.")
        missing = [k for k in ("rootpw", "pw1", "relaypw", "kpass") if k in draft.SECRET_KEYS and not sec.get(k)]
        self.sout.delete("1.0", "end")
        self._swrite(f">> Unfinished setup from {d.get('saved')} restored: steps 1 to {n} are done.")
        self._swrite(f"   Press Retry failed step to continue with step {n + 1}."
                     + ("" if not missing or sys.platform == "win32" else
                        " Type the passwords again first (they are kept only on Windows)."))

    def _f_link_changed(self):
        self.e_relaypw.state(["!disabled"] if self.v_link.get() == "wireguard" and not self.setup_running
                             else ["disabled"])

    def _setup_buttons(self):
        run = self.setup_running
        done = bool(self.engine and self.engine.result.get("finished"))
        self.b_sstart.state(["disabled"] if run else ["!disabled"])
        self.b_sretry.state(["!disabled"] if (not run and self.setup_failed is not None) else ["disabled"])
        self.b_sstop.state(["!disabled"] if run else ["disabled"])
        self.b_setup_back.state(["disabled"] if run else ["!disabled"])
        for e in self.s_entries:
            e.state(["disabled"] if run else ["!disabled"])
        for b in self.s_after:
            b.state(["!disabled"] if done and not run else ["disabled"])
        if self.setup_role == "forger":
            for b in self.s_after[:2]:
                b.state(["disabled"])
        for e in getattr(self, "f_entries", []):
            e.state(["disabled"] if run else ["!disabled"])
        for b in getattr(self, "b_srole", {}).values():
            b.state(["disabled"] if run else ["!disabled"])

    def _slog(self, text):
        self.q.put(("slog", text))

    def _swrite(self, text):
        low = text.lower()
        tag = ("ok" if "[ ok ]" in low or "setup complete" in low else
               "bad" if text.startswith("!!") or "[fail]" in low else
               "warn" if "[warn]" in low else "me" if text.lstrip().startswith(">> ") else None)
        self.sout.insert("end", text + "\n", tag or ())
        self.sout.see("end")

    def _step_state(self, i, st):
        self.step_states[i] = st
        if st in ("ok", "fail") and self.engine is not None:
            self.draft_step = i + 1 if st == "ok" else i
            self._save_draft()
        f, ic, lb = self.step_rows[i]
        sym, col, tcol = {"run": ("◐", C["warn"], C["ink"]), "ok": ("✓", C["ok"], C["ink"]),
                          "fail": ("✗", C["brick"], C["brick"]), "todo": ("○", C["faint"], C["mute"]),
                          "skip": ("-", C["faint"], C["faint"])}[st]
        ic.config(text=sym, fg=col)
        lb.config(fg=tcol, font=(FONT[0], 10, "bold") if st == "run" else FONT)

    def _setup_params(self):
        v = {k: x.get().strip() for k, x in self.sv.items()}
        if v["pw1"] != self.sv["pw1"].get() or v["pw1"] != v["pw2"]:
            raise setup.SetupError("The two passwords for the new user are not the same "
                                   "(or have spaces at the start or end).")
        try:
            port = int(v["port"] or 22)
        except ValueError:
            raise setup.SetupError("SSH port must be a number.")
        _, _, _ = ops.ensure_key(self.cfg["key"])
        p = dict(host=v["host"], port=port, admin_user=v["admin"] or "root",
                 admin_password=self.sv["rootpw"].get(), admin_key=v["adminkey"], user=v["user"],
                 user_password=self.sv["pw1"].get(), key=self.cfg["key"], harden=self.v_harden.get())
        if self.setup_role == "forger":
            rel = next((x for x in self.cfg["nodes"] if watch.node_name(x) == self.fv["relay"].get()), None)
            if rel and not rel.get("key"):
                rel = dict(rel, key=self.cfg["key"])
            p.update(relay=rel or {}, relay_name=self.fv["relay"].get(), link=self.v_link.get(),
                     relay_sudo=self.fv["relaypw"].get(), address=self.fv["address"].get().strip(),
                     consensus_key=self.fv["ckey"].get().strip(), node_key=self.fv["nkey"].get().strip(),
                     key_pass=self.fv["kpass"].get())
            for k in ("consensus_key", "node_key"):
                if p[k] and not Path(p[k]).is_file():
                    raise setup.SetupError(f"File not found: {p[k]}")
        return p

    def start_setup(self):
        try:
            p = self._setup_params()
            cls = forger.ForgerSetup if self.setup_role == "forger" else setup.Setup
            eng = cls(p, self._slog, lambda i, st: self.ui(self._step_state, i, st), self._ask_trust_blocking)
            eng.validate()
        except setup.SetupError as e:
            messagebox.showwarning("Set up new node", str(e), parent=self)
            return
        if self.setup_role == "forger":
            msg = (f"Set up a forger as {p['user']} on {p['host']}, using the relay {p['relay_name']}?\n\n"
                   "The tool will update Ubuntu, create the user, close every port but SSH, reboot once, install "
                   "and verify heartwood, " + ("build a WireGuard tunnel to the relay, " if p["link"] == "wireguard"
                                               else "") +
                   "let the relay admit the forger (it restarts once), copy the consensus key and its passphrase, "
                   "run config forger, and start the forger (with --never-signed if this validator has no "
                   "signing record yet).\n\nOne consensus key on exactly one forger: make sure no other forger "
                   "or core runs this validator.")
        else:
            msg = (f"Set up {p['user']} on {p['host']}?\n\nThe tool will update Ubuntu, create the user, "
                   "turn on the firewall, reboot the server once, install and verify heartwood, create a "
                   "node key and start the relay.\n\nUse this on a fresh VPS. An existing node key on the "
                   "server is never overwritten.")
        if not messagebox.askyesno("Set up new node", msg, parent=self):
            return
        self.engine = eng
        names = [t for _i, t, _f in eng.steps]
        for i, (f, ic, lb) in enumerate(self.step_rows):
            if i < len(names):
                lb.config(text=names[i])
                f.pack(anchor="w", fill="x", before=self.l_result)
                self._step_state(i, "todo")
            else:
                f.pack_forget()
        self.sout.delete("1.0", "end")
        self.l_result.config(text="")
        self.step_states = {i: "todo" for i in range(len(names))}
        start, pend = 0, getattr(self, "pending_draft", None)
        self.pending_draft = None
        if pend and pend.get("role") == self.setup_role and pend.get("step"):
            start = min(int(pend["step"]), len(names) - 1)
            eng.result.update(pend.get("result") or {})
            for i in range(start):
                self._step_state(i, "todo")
                self.step_states[i] = "ok"
                self.step_rows[i][1].config(text="✓", fg=C["ok"])
            self._swrite(f">> Continuing the unfinished setup with step {start + 1}.")
        self.draft_step = start
        self._save_draft()
        self._run_setup(start)

    def retry_setup(self):
        if self.engine and self.setup_failed is not None:
            try:
                fresh = self._setup_params()
            except setup.SetupError as e:
                messagebox.showwarning("Set up new node", str(e), parent=self)
                return
            self.engine.p.update(admin_password=fresh["admin_password"], admin_key=fresh["admin_key"],
                                 user_password=fresh["user_password"])
            for k in ("relay_sudo", "key_pass"):
                if k in fresh:
                    self.engine.p[k] = fresh[k]
            self._run_setup(self.setup_failed)

    def stop_setup(self):
        if self.setup_stop:
            self.setup_stop.set()
            self.l_stask.config(text="Stopping after the current step...")

    def _run_setup(self, start):
        self.setup_running = True
        self.setup_failed = None
        self.setup_stop = threading.Event()
        self.l_stask.config(text="Setup running. Keep this window open.")
        self._setup_buttons()
        eng, stop = self.engine, self.setup_stop

        def run():
            failed = None
            try:
                failed = eng.run(start, stop)
            except Exception as e:  # noqa: BLE001
                self._slog("!! " + str(e))
                failed = start
            self.ui(self._setup_done, failed)
        threading.Thread(target=run, daemon=True).start()

    def _setup_done(self, failed):
        self.setup_running = False
        self.setup_failed = failed
        eng = self.engine
        if failed is None:
            draft.clear()
            self.draft_step = 0
            self.cfg.update(host=eng.p["host"], port=eng.p["port"], user=eng.p["user"], key=eng.p["key"])
            if isinstance(eng, forger.ForgerSetup):
                watch.upsert_node(self.cfg, eng.p["host"], eng.p["port"], eng.p["user"], eng.p["key"], watch=True,
                                  role="forger", relay=eng.p["relay_name"], address=eng.p["address"],
                                  link=eng.p["link"])
                self.cfg.setdefault("validator", {}).setdefault("address", eng.p["address"])
            else:
                watch.upsert_node(self.cfg, eng.p["host"], eng.p["port"], eng.p["user"], eng.p["key"], watch=True,
                                  role="relay")
            ops.save_config(self.cfg)
            self._fill_nodes()
            self._render_deployed()
            if isinstance(eng, forger.ForgerSetup):
                self.l_stask.config(text="Forger set up. Save the report, then open its page.")
                self.l_result.config(
                    text=("First start with --never-signed: the tool removes the flag after the first block "
                          "(keep alerts on, or use the forger page)." if eng.result.get("never_signed") else
                          "Signing record found: normal start.") +
                    ("" if eng.result.get("registered", True) else
                     "\n\nNot registered yet: register in the Desktop Wallet."), foreground=C["ok"])
            else:
                self.l_stask.config(text="Setup complete. Save the key backup, then open the node page.")
                self.l_result.config(text=f"Node ID\n{eng.result.get('node_id', '')}\n\nSave the node key and "
                                          "the passphrase to two different places.", foreground=C["ok"])
        else:
            self.l_stask.config(text=f"Stopped at step {failed + 1}. Fix the cause shown below, then "
                                     "Retry failed step.")
        self._setup_buttons()

    def _ask_trust_blocking(self, e):
        ev, res = threading.Event(), {}

        def ask():
            res["ok"] = messagebox.askyesno(
                "New server key",
                f"First connection to {e.hostname}.\n\nServer key fingerprint:\n{e.key.get_name()} "
                f"{ops.fingerprint(e.key)}\n\nYou can compare it in your provider's web console with:\n"
                "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub\n\nTrust this server and continue?",
                parent=self)
            ev.set()
        self.ui(ask)
        ev.wait()
        return res.get("ok", False)

    def setup_download(self, what):
        eng = self.engine
        remote, name = ((".config/heartwood/testnet/node.key", "node.key") if what == "node.key"
                        else ("heartwood-node.pass", "heartwood-node.pass"))
        local = filedialog.asksaveasfilename(parent=self, title="Save " + name, initialfile=name)
        if not local:
            return

        def run():
            try:
                n = eng._user()
                home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
                n.get(f"{home}/{remote}", local)
                self._slog(f">> Saved {name} to {local}")
                self._slog("   Keep the node key and the passphrase in different places.")
            except Exception as e:  # noqa: BLE001
                self._slog(f"!! Could not save {name}: {e}")
        threading.Thread(target=run, daemon=True).start()

    def save_report(self):
        local = filedialog.asksaveasfilename(parent=self, title="Save setup report", defaultextension=".txt",
                                             initialfile=f"iceroot-node-{self.engine.p['host']}.txt")
        if local:
            Path(local).write_text(self.engine.report(), encoding="utf-8")
            self._slog(f">> Report saved to {local}")

    def setup_to_monitor(self):
        if self.node:
            self.node.close()
            self.node = None
        self.monitor_started = False
        self.show("monitor")

    # ------------------------------------------------------------ saved nodes
    def open_node(self, name=None):
        """Open a deployed node's own page (or an empty page to add an existing node)."""
        if self.cur_screen != "monitor":
            self.show("monitor")
        if name:
            if watch.node_name(self._current_node() or {"host": "", "user": "", "port": 22}) != name:
                self.pick_node(name)
            elif not (self.node and self.node.alive()):
                self.task(self._t_status, f"Connecting to {name}")
        else:
            if self.node:
                self.node.close()
                self.node = None
            self.v_host.set(""); self.v_user.set(""); self.v_port.set("22"); self.v_role.set("Relay")
            self.cfg["current"] = ""
            self._fill_nodes()
            self._apply_role()
            self.log("Fill in the address, port, username and role of the existing node, then Set up key "
                     "login (once), Connect and Save node.", "dim")

    def _fill_nodes(self):
        names = [watch.node_name(n) for n in self.cfg["nodes"]]
        self.cb_nodes["values"] = names
        cur = self.cfg.get("current")
        self.v_node.set(cur if cur in names else "")
        n = self._current_node()
        self.v_watch.set(bool(n and n.get("watch")))

    def _current_node(self):
        host, user = self.v_host.get().strip(), self.v_user.get().strip()
        try:
            port = int(self.v_port.get().strip() or 22)
        except ValueError:
            return None
        for n in self.cfg["nodes"]:
            if (n["host"], int(n["port"]), n["user"]) == (host, port, user):
                return n
        return None

    def pick_node(self, name):
        n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == name), None)
        if not n or self.busy:
            return
        if self.stop_logs is not None:
            self.toggle_logs()
        if self.node:
            self.node.close()
            self.node = None
        self.v_host.set(n["host"]); self.v_port.set(str(n["port"])); self.v_user.set(n["user"])
        self.v_role.set("Forger" if watch.role(n) == "forger" else "Relay")
        self.cfg.update(host=n["host"], port=n["port"], user=n["user"], current=name)
        if n.get("key"):
            self.cfg["key"] = n["key"]
        ops.save_config(self.cfg)
        self.installed = None
        self.last_fstatus = None
        for v, sub in list(self.stat.values()) + list(self.fstat.values()):
            v.config(text="-", foreground=C["ink"]); sub.config(text="")
        self._apply_role()
        self._fill_nodes()
        self._show_alert_stat()
        self.task(self._t_status, f"Connecting to {name}")

    def save_node(self):
        try:
            host, port, user = self._conn_fields()
        except ValueError as e:
            messagebox.showwarning("Save node", str(e), parent=self)
            return
        n = watch.upsert_node(self.cfg, host, port, user, self.cfg["key"], watch=self.v_watch.get(),
                              role=self.role())
        ops.save_config(self.cfg)
        self._fill_nodes()
        self._apply_role()
        self._render_deployed()
        self.log(f">> Saved node {watch.node_name(n)}", "ok")

    def remove_node(self):
        n = self._current_node()
        if not n:
            return
        if messagebox.askyesno("Remove node", f"Remove {watch.node_name(n)} from the saved nodes?\n\n"
                               "Nothing changes on the server; its status history is kept.", parent=self):
            self.cfg["nodes"].remove(n)
            self.cfg["current"] = ""
            ops.save_config(self.cfg)
            self._fill_nodes()
            self._render_deployed()

    def toggle_watch(self):
        n = self._current_node()
        if not n:
            self.save_node()
            n = self._current_node()
        if n:
            n["watch"] = self.v_watch.get()
            ops.save_config(self.cfg)
            self._show_alert_stat()

    # ------------------------------------------------------------ alerts, tray
    def _notify(self, node, level, title, text):
        """Called by the watcher thread."""
        msg = f"{node}: {text}" if text else node
        self.log(f"{'!!' if level == 'bad' else '>>'} [alert] {title} - {msg}",
                 "bad" if level == "bad" else "ok" if level == "ok" else "warn")
        if self.tray is not None:
            try:
                self.tray.notify(msg, title)
            except Exception:  # noqa: BLE001
                pass
        self.ui(self._update_tray_icon)

    def _watch_status(self, name, d, pr):
        self.node_problems[name] = pr
        n = self._current_node()
        if n and watch.node_name(n) == name and d is not None and not self.busy:
            self.installed = ops.installed_version(d) or self.installed
            if watch.role(n) == "forger":
                self._show_fstatus(d)
            else:
                self._show_status(d)
        self._render_deployed()
        self._show_alert_stat()
        self._update_tray_icon()

    def _show_alert_stat(self):
        v, sub = (self.fstat if self.role() == "forger" else self.stat)["alerts"]
        al = self.cfg["alerts"]
        n = self._current_node()
        if not al.get("enabled"):
            v.config(text="Off", foreground=C["mute"]); sub.config(text="Alerts and tray...")
            return
        if not (n and n.get("watch")):
            v.config(text="Not watched", foreground=C["mute"]); sub.config(text="tick Watch with alerts")
            return
        pr = self.node_problems.get(watch.node_name(n))
        if pr is None:
            v.config(text="On", foreground=C["ok"]); sub.config(text=f"every {al['interval']} min")
        elif pr:
            v.config(text=f"{len(pr)} problem" + ("s" if len(pr) > 1 else ""), foreground=C["brick"])
            sub.config(text="; ".join(watch.TITLES.get(k, k) for k in pr))
        else:
            v.config(text="All good", foreground=C["ok"]); sub.config(text=f"checked every {al['interval']} min")

    def _tray_image(self, bad=False):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), 12, fill=(18, 35, 63, 255))
        col = (236, 91, 64, 255) if bad else (102, 193, 140, 255)
        d.line([(10, 36), (22, 36), (28, 18), (36, 48), (42, 30), (54, 30)], fill=col, width=6, joint="curve")
        return img

    def _sync_tray(self):
        want = bool(pystray) and self.cfg["alerts"].get("enabled") and self.cfg["alerts"].get("tray", True)
        if want and self.tray is None:
            M = pystray.MenuItem
            menu = pystray.Menu(
                M(f"IceRoot Node Tool {VERSION}", None, enabled=False),
                M(lambda _i: f"Update to {self.tool_rel['version']}" if self.tool_rel else "Update",
                  lambda *_: self.ui(self._tray_update), visible=lambda _i: bool(self.tool_rel)),
                pystray.Menu.SEPARATOR,
                M("Open IceRoot Node Tool", lambda *_: self.ui(self._show_window), default=True),
                M("Check nodes now", lambda *_: self.watcher.check_now()),
                M("Check for updates", lambda *_: self.ui(self._tray_check_update)),
                pystray.Menu.SEPARATOR,
                M("Exit", lambda *_: self.ui(self._quit_all)))
            try:
                self.tray = _tray_icon_class()("IceRootNodeTool", self._tray_image(), "IceRoot Node Tool", menu)
                self.tray.run_detached()
            except Exception as e:  # noqa: BLE001
                self.tray = None
                self.log(f"!! Tray icon not available: {e}", "warn")
        elif not want and self.tray is not None:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                pass
            self.tray = None

    def _update_tray_icon(self):
        if self.tray is None:
            return
        bad = sum(1 for p in self.node_problems.values() if p)
        try:
            self.tray.icon = self._tray_image(bad=bool(bad))
            self.tray.title = "IceRoot Node Tool: " + (f"{bad} node(s) with problems" if bad else "all good")
        except Exception:  # noqa: BLE001
            pass

    def whats_new(self):
        """Changes per version, from the CHANGELOG.md that ships with the tool."""
        try:
            text = (ops.HERE / "CHANGELOG.md").read_text("utf-8")
        except OSError:
            webbrowser.open("https://zuizzi.github.io/iceroot-node-guide/tool/#changes")
            return
        for w in self.winfo_children():
            if isinstance(w, tk.Toplevel) and w.title() == "What's new":
                w.lift()
                return
        win = tk.Toplevel(self)
        win.title("What's new")
        win.configure(bg=C["panel"])
        win.geometry("720x520")
        win.transient(self)
        ttk.Label(win, text=f"IceRoot Node Tool {VERSION} - what's new", style="H.TLabel",
                  padding=(14, 10, 14, 4)).pack(anchor="w")
        frame = ttk.Frame(win, style="Panel.TFrame", padding=(14, 0, 14, 0))
        frame.pack(fill="both", expand=True)
        sb = ttk.Scrollbar(frame)
        sb.pack(side="right", fill="y")
        t = tk.Text(frame, wrap="word", bg=C["field"], fg=C["ink"], relief="flat", padx=12, pady=10,
                    font=(FONT[0], 10), yscrollcommand=sb.set, highlightthickness=0, borderwidth=0)
        t.pack(fill="both", expand=True)
        sb.config(command=t.yview)
        t.tag_configure("h", font=(FONT[0], 11, "bold"), foreground=C["accent"], spacing1=10, spacing3=4)
        blocks = []  # ("h", text) or ("li", text)
        for line in text.splitlines():
            if line.startswith("## "):
                blocks.append(["h", f"Version {line[3:].strip()}"])
            elif line.startswith("- "):
                blocks.append(["li", line[2:].strip()])
            elif line.startswith("  ") and line.strip() and blocks and blocks[-1][0] == "li":
                blocks[-1][1] += " " + line.strip()
        for kind, body in blocks:
            t.insert("end", (body if kind == "h" else "\u2022 " + body) + "\n", kind)
        t.tag_configure("li", lmargin1=6, lmargin2=20, spacing3=3)
        t.config(state="disabled")
        bar = ttk.Frame(win, style="Panel.TFrame", padding=(14, 8))
        bar.pack(fill="x")
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
        win.bind("<Escape>", lambda _e: win.destroy())

    def _show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        if time.time() - getattr(self, "_last_upd_check", 0) > 3600:
            self._start_update_check()

    def _tray_update(self):
        self._show_window()
        self.show("home")
        self.update_tool()

    def _tray_check_update(self):
        self._show_window()
        self.show("home")
        self._start_update_check(True)

    def _startup_file(self):
        appdata = Path(__import__("os").environ.get("APPDATA", ""))
        return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "IceRoot Node Tool.cmd"

    def _set_autostart(self, on):
        if not ops.is_windows():
            return
        f = self._startup_file()
        if on:
            exe = Path(sys.executable)
            if getattr(sys, "frozen", False):  # installed .exe
                line = f'@start "" "{exe}" --tray'
            else:
                pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
                line = f'@start "" "{pyw}" "{Path(__file__).resolve()}" --tray'
            f.write_text(line + "\r\n", encoding="utf-8")
        elif f.exists():
            f.unlink()

    def open_alerts(self):
        al = self.cfg["alerts"]
        d = tk.Toplevel(self)
        d.title("Alerts and tray")
        d.configure(bg=C["panel"], padx=20, pady=16)
        d.transient(self)
        d.resizable(False, False)
        v = {k: tk.BooleanVar(value=bool(al.get(k))) for k in ("enabled", "behind", "disk", "release", "tray", "autostart")}
        iv = tk.StringVar(value=str(al.get("interval", 5)))
        ttk.Label(d, text="Background checks", style="H.TLabel").pack(anchor="w")
        ttk.Checkbutton(d, text="Check watched nodes in the background", variable=v["enabled"]).pack(anchor="w", pady=(6, 0))
        r = ttk.Frame(d, style="Panel.TFrame")
        r.pack(anchor="w", padx=(22, 0), pady=4)
        ttk.Label(r, text="every", style="Panel.TLabel").pack(side="left")
        ttk.Combobox(r, textvariable=iv, values=["2", "5", "10", "15", "30", "60"], width=4,
                     state="readonly").pack(side="left", padx=6)
        ttk.Label(r, text="minutes", style="Panel.TLabel").pack(side="left")
        ttk.Label(d, text="Notify me when", style="H.TLabel").pack(anchor="w", pady=(12, 0))
        ttk.Label(d, text="Always: relay stops, server unreachable, wrong chain, no peers, and when it recovers.",
                  style="Hint.TLabel", wraplength=380, justify="left").pack(anchor="w")
        ttk.Checkbutton(d, text=f"the relay falls behind the network (> {watch.BEHIND_BLOCKS} blocks)",
                        variable=v["behind"]).pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(d, text=f"the disk is {al.get('disk_pct', 90)}% full", variable=v["disk"]).pack(anchor="w")
        ttk.Checkbutton(d, text="a new heartwood release is out", variable=v["release"]).pack(anchor="w")
        ttk.Label(d, text="Tray", style="H.TLabel").pack(anchor="w", pady=(12, 0))
        tray_ok = bool(pystray)
        c1 = ttk.Checkbutton(d, text="Keep running in the tray when the window is closed", variable=v["tray"])
        c1.pack(anchor="w", pady=(4, 0))
        c2 = ttk.Checkbutton(d, text="Start with Windows (in the tray)", variable=v["autostart"])
        c2.pack(anchor="w")
        if not tray_ok:
            c1.state(["disabled"]); c2.state(["disabled"])
            ttk.Label(d, text="The tray icon needs the pystray and pillow packages.",
                      style="Hint.TLabel").pack(anchor="w")
        ttk.Label(d, text="Checks run only while the tool runs. Notifications appear as Windows messages.",
                  style="Hint.TLabel", wraplength=380, justify="left").pack(anchor="w", pady=(10, 0))

        def save():
            for k, var in v.items():
                al[k] = var.get()
            al["interval"] = int(iv.get())
            if not tray_ok:
                al["tray"] = al["autostart"] = False
            try:
                self._set_autostart(al["autostart"] and al["enabled"])
            except OSError as e:
                self.log(f"!! Could not change Start with Windows: {e}", "bad")
            ops.save_config(self.cfg)
            self._sync_tray()
            self._show_alert_stat()
            self.watcher.check_now()
            d.destroy()
        f = ttk.Frame(d, style="Panel.TFrame")
        f.pack(fill="x", pady=(14, 0))
        ttk.Button(f, text="Cancel", command=d.destroy).pack(side="right")
        ttk.Button(f, text="Save", style="Accent.TButton", command=save).pack(side="right", padx=6)
        d.bind("<Escape>", lambda _e: d.destroy())
        d.grab_set()

    # ------------------------------------------------------------ history chart
    def open_history(self):
        n = self._current_node()
        if not n:
            try:
                host, port, user = self._conn_fields()
            except ValueError as e:
                messagebox.showwarning("History", str(e), parent=self)
                return
            n = {"host": host, "port": port, "user": user}
        HistoryWindow(self, n)

    def _quit(self):
        if self.tray is not None and self.cfg["alerts"].get("tray") and self.cfg["alerts"].get("enabled") \
                and not self.setup_running:
            self.withdraw()
            if not self.tray_told:
                self.tray_told = True
                try:
                    self.tray.notify("Still watching your nodes. Right-click the tray icon for Exit.",
                                     "IceRoot Node Tool")
                except Exception:  # noqa: BLE001
                    pass
            return
        self._quit_all()

    # ------------------------------------------------------------ validator screen
    V_STEPS = (("synced", "Relay synced and reachable (sync proof)"),
               ("applied", "Applied on Discord with address and sync proof"),
               ("funded", "Registration ROOT received (about 250)"),
               ("registered", "Registered in the Desktop Wallet"),
               ("forger", "Forger online (attestation shown)"),
               ("proposal", "Proposal published on the validator portal"),
               ("contrib", "Contributions logged on the portal"),
               ("bound", "Mainnet address bound (when it opens)"))
    V_VIEWS = ("Discord application", "Validator portal", "Forger setup commands", "Upgrade order", "Key rules",
               "Key backups")
    TESTNET_OPEN = 1797012000   # 11 Dec 2026 18:00 UTC, public testnet
    MAINNET_PLAN = 1801785600   # 5 Feb 2027 00:00 UTC, planned mainnet launch
    PORTAL_URL = "https://validators.iceroot.com/my-validator"

    def _build_validator(self, S):
        vc = self.cfg.setdefault("validator", {})
        vc.setdefault("checks", {})
        self.v_proof = None
        self.v_nodeid = vc.get("node_id", "")
        top = ttk.Frame(S, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        ttk.Button(top, text="< Start", style="Back.TButton", command=lambda: self.show("home")).pack(
            side="left", padx=(0, 12), pady=(4, 0))
        ttk.Label(top, text="IceRoot Validator", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="public testnet", foreground=C["mute"]).pack(side="left", padx=10, pady=(6, 0))
        self.l_vclock = ttk.Label(top, text="", foreground=C["accent"])
        self.l_vclock.pack(side="right", pady=(6, 0))
        self._v_clock()
        body = ttk.Frame(S, padding=(16, 4, 16, 0))
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body, style="Panel.TFrame", padding=14)
        left.pack(side="left", fill="y")
        ttk.Label(left, text="Your validator", style="H.TLabel").pack(anchor="w")
        self.vv = {k: tk.StringVar(value=str(vc.get(k, d))) for k, d in
                   (("node", self.cfg.get("current", "")), ("address", ""), ("name", ""), ("p2p", "17668"))}

        def row(label, key, width=34, hint=None):
            ttk.Label(left, text=label, style="Mute.TLabel").pack(anchor="w", pady=(6, 1))
            if key == "node":
                w = ttk.Combobox(left, textvariable=self.vv[key], state="readonly", width=width - 3,
                                 values=[watch.node_name(n) for n in self.cfg["nodes"]
                                         if watch.role(n) == "relay"])
                self.cb_vnode = w
            else:
                w = ttk.Entry(left, textvariable=self.vv[key], width=width)
            w.pack(anchor="w")
            if hint:
                ttk.Label(left, text=hint, style="Hint.TLabel", wraplength=280, justify="left").pack(anchor="w")
        row("Relay node", "node", hint="A deployed relay node (see the start screen).")
        row("Validator account address", "address",
            hint="tice1... from the Desktop Wallet. The account key stays in the wallet, never on a server.")
        r2 = ttk.Frame(left, style="Panel.TFrame")
        r2.pack(anchor="w", fill="x")
        for col, (lab, key, w) in enumerate((("Validator name (optional)", "name", 20), ("P2P port", "p2p", 8))):
            ttk.Label(r2, text=lab, style="Mute.TLabel").grid(row=0, column=col, sticky="w", pady=(6, 1))
            ttk.Entry(r2, textvariable=self.vv[key], width=w).grid(row=1, column=col, sticky="w", padx=(0, 10))
        ttk.Label(left, text="Name: 1 to 20 lowercase letters a-z.", style="Hint.TLabel").pack(anchor="w")
        self.v_vwatch = tk.BooleanVar(value=bool(self.cfg["alerts"].get("validator")))
        ttk.Checkbutton(left, text="Watch this validator (seat, rank, status, forger)", variable=self.v_vwatch,
                        command=self._v_watch_toggle).pack(anchor="w", pady=(8, 0))
        self.l_vwatch = ttk.Label(left, text="", style="Hint.TLabel", wraplength=330, justify="left")
        self.l_vwatch.pack(anchor="w")
        self._v_watch_hint()
        for k, var in self.vv.items():
            var.trace_add("write", lambda *_a, k=k: self._v_changed(k))

        bf = ttk.Frame(left, style="Panel.TFrame")
        bf.pack(anchor="w", fill="x", pady=(12, 0))
        self.v_buttons = []
        for i, (text, cmd, style) in enumerate((("Check sync proof", self.v_sync_proof, "Accent.TButton"),
                                                 ("Doctor (onboarding)", self.v_doctor, "TButton"),
                                                 ("Validator status", self.v_status, "TButton"))):
            b = ttk.Button(bf, text=text, command=cmd, style=style, width=17 if i else 34)
            b.grid(row=0 if i == 0 else 1, column=0 if i < 2 else 1, columnspan=2 if i == 0 else 1,
                   sticky="w", pady=2, padx=(0, 6) if i == 1 else 0)
            self.v_buttons.append(b)

        ttk.Label(left, text="Next steps", style="H.TLabel").pack(anchor="w", pady=(14, 2))
        self.v_checks = {}
        for key, text in self.V_STEPS:
            var = tk.BooleanVar(value=bool(vc["checks"].get(key)))
            ttk.Checkbutton(left, text=text, variable=var,
                            command=lambda k=key, v=var: self._v_check(k, v.get())).pack(anchor="w")
            self.v_checks[key] = var
        links = ttk.Frame(left, style="Panel.TFrame")
        links.pack(anchor="w", pady=(12, 0))
        for i, (text, url) in enumerate((("Discord", "https://discord.gg/aXBJrTGyZH"),
                                         ("Validator docs", "https://docs.iceroot.com/network/validators/"),
                                         ("Hardening", "https://docs.iceroot.com/validators/hardening/"),
                                         ("Portal", "https://validators.iceroot.com/my-validator"),
                                         ("Explorer", None))):
            lab = tk.Label(links, text=text, bg=C["panel"], fg=C["accent"], cursor="hand2",
                           font=(FONT[0], 9, "underline"))
            lab.grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 12))
            lab.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u) if u else self._v_explorer())

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        head = ttk.Frame(right)
        head.pack(fill="x")
        ttk.Label(head, text="Show").pack(side="left")
        self.v_view = tk.StringVar(value=self.V_VIEWS[0])
        cbv = ttk.Combobox(head, textvariable=self.v_view, values=self.V_VIEWS, state="readonly", width=24)
        cbv.pack(side="left", padx=6)
        cbv.bind("<<ComboboxSelected>>", lambda _e: self._v_render())
        self.b_vopen = ttk.Button(head, text="Open Discord", command=self._v_open)
        self.b_vopen.pack(side="right")
        ttk.Button(head, text="Copy", style="Accent.TButton", command=self.v_copy).pack(side="right", padx=6)
        tf = ttk.Frame(right)
        tf.pack(fill="x", pady=(6, 0))
        self.v_text = tk.Text(tf, height=16, bg=C["field"], fg=C["ink"], insertbackground=C["ink"],
                              font=MONO, relief="solid", bd=1, wrap="word", padx=10, pady=8,
                              highlightthickness=0)
        vsb = ttk.Scrollbar(tf, command=self.v_text.yview)
        self.v_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.v_text.pack(side="left", fill="x", expand=True)
        self.v_text.bind("<Key>", lambda e: None if (e.state & 4 and e.keysym.lower() in ("c", "a")) else "break")
        self.l_vtask = ttk.Label(right, text="Ready", foreground=C["mute"])
        self.l_vtask.pack(anchor="w", pady=(8, 0))
        self.vout = tk.Text(right, bg=C["term"], fg=C["termink"], font=MONO, relief="flat", wrap="word",
                            padx=10, pady=8, height=10)
        self.vout.pack(fill="both", expand=True, pady=(4, 0))
        for tag, col in (("ok", C["t_ok"]), ("bad", C["t_bad"]), ("warn", C["t_warn"]), ("me", C["t_me"]),
                         ("dim", C["t_dim"])):
            self.vout.tag_configure(tag, foreground=col)
        self._v_render()

    def _v_changed(self, key):
        vc = self.cfg["validator"]
        vc[key] = self.vv[key].get().strip()
        ops.save_config(self.cfg)
        self._v_render()
        if hasattr(self, "v_vwatch"):
            self._v_watch_hint()

    def _v_check(self, key, val):
        self.cfg["validator"]["checks"][key] = bool(val)
        ops.save_config(self.cfg)

    def _v_auto(self, key):
        self.v_checks[key].set(True)
        self._v_check(key, True)

    def _v_clock(self):
        """Countdown to the public testnet, then to the planned mainnet launch."""
        if not hasattr(self, "l_vclock") or not self.l_vclock.winfo_exists():
            return
        now = time.time()

        def span(sec):
            d, rem = divmod(int(sec), 86400)
            h, m = rem // 3600, rem % 3600 // 60
            return f"{d} d {h} h" if d else f"{h} h {m} min"
        if now < self.TESTNET_OPEN:
            text = f"Public testnet opens in {span(self.TESTNET_OPEN - now)}  (11 Dec 18:00 UTC)"
        elif now < self.MAINNET_PLAN:
            text = f"Testnet live  |  mainnet planned for 5 Feb 2027, in {span(self.MAINNET_PLAN - now)}"
        else:
            text = "Mainnet launch date reached: check the IceRoot announcements"
        self.l_vclock.config(text=text)
        self.after(30_000, self._v_clock)

    def _v_explorer(self):
        """Open the validator page (by name), the account page (by address) or the testnet explorer."""
        name, addr = self.vv["name"].get().strip().lower(), self.vv["address"].get().strip()
        if name:
            url = f"https://scan.iceroot.com/validator/{name}?net=testnet"
        elif addr:
            url = f"https://scan.iceroot.com/account/{addr}?net=testnet"
        else:
            url = "https://scan.iceroot.com/?net=testnet"
        webbrowser.open(url)

    def _v_watch_toggle(self):
        on = self.v_vwatch.get()
        self.cfg["alerts"]["validator"] = on
        vc = self.cfg["validator"]
        if on:
            n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == vc.get("node")), None)
            if n and not n.get("watch"):
                n["watch"] = True
                if getattr(self, "v_watch", None) is not None and self._current_node() is n:
                    self.v_watch.set(True)
            if not self.cfg["alerts"].get("enabled"):
                self.cfg["alerts"]["enabled"] = True
                self._sync_tray()
        ops.save_config(self.cfg)
        self._v_watch_hint()
        if on:
            self.watcher.check_now()

    def _v_watch_hint(self, text=None):
        if not hasattr(self, "l_vwatch"):
            return
        vc = self.cfg["validator"]
        if text is None:
            if not self.v_vwatch.get():
                text = "Alerts in the tray when the validator registers, gains or loses its seat, " \
                       "moves 5+ ranks, changes status or the forger stops attesting."
            elif not vc.get("node"):
                text = "Pick the relay node above; the check runs on it."
            elif not (vc.get("address") or vc.get("name")):
                text = "Fill in the validator account address or name."
            else:
                text = f"On: checked with the relay every {self.cfg['alerts'].get('interval', 5)} min."
        self.l_vwatch.config(text=text)

    def _v_watch_result(self, cur, count):
        t = time.strftime("%H:%M")
        if not cur.get("registered"):
            text = f"{t}: not registered yet ({count} validators on the network)."
        elif cur.get("seated"):
            att = "forger attesting" if watch.attesting(cur) else "no current attestation"
            text = f"{t}: '{cur.get('name')}' seated, rank {cur.get('rank')} (round {cur.get('round')}), {att}."
        else:
            text = f"{t}: '{cur.get('name')}' registered, not seated (status {cur.get('status') or '-'})."
        self._v_watch_hint(text)

    def _vlog(self, text, tag=None):
        def w():
            low = text.lower()
            t = tag or ("ok" if "[ ok ]" in low or text.startswith("OK ") else
                        "bad" if text.startswith("!!") or "[fail]" in low or text.startswith("FAIL") else
                        "warn" if "[warn]" in low or text.startswith("WARN") else
                        "me" if text.startswith(">> ") else None)
            self.vout.insert("end", text + "\n", t or ())
            self.vout.see("end")
        self.ui(w)

    def _v_node(self):
        name = self.vv["node"].get()
        n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == name), None)
        if n and watch.role(n) == "forger":   # the API runs on the relay, never on the forger
            n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == n.get("relay")), None)
        if not n:
            raise ValueError("Pick a saved relay node (save it in Monitor first).")
        return n

    def _v_task(self, label, fn):
        if self.busy:
            return
        try:
            n = self._v_node()
        except ValueError as e:
            messagebox.showwarning("Validator", str(e), parent=self)
            return
        self.busy = True
        for b in self.v_buttons:
            b.state(["disabled"])
        self.l_vtask.config(text=label + "...")
        self._vlog(f"\n== {label}  {time.strftime('%H:%M:%S')}", "dim")

        def run():
            node = None
            try:
                node = ops.Node(n["host"], n["port"], n["user"], n.get("key") or self.cfg["key"]).connect()
                fn(n, node)
            except ops.UnknownHost as e:
                self._vlog(f"!! Unknown server key for {e.hostname}. Connect once in Monitor to trust it.")
            except Exception as e:  # noqa: BLE001
                self._vlog("!! " + (str(e) or e.__class__.__name__))
            finally:
                if node:
                    node.close()
                self.ui(self._v_done)
        threading.Thread(target=run, daemon=True).start()

    def _v_done(self):
        self.busy = False
        for b in self.v_buttons:
            b.state(["!disabled"])
        self.l_vtask.config(text="Ready")
        self._refresh_buttons()

    SYNC_PROOF_CMD = ("curl -fsS -X POST http://127.0.0.1:17669/api/network/status "
                      "-H 'content-type: application/json' "
                      "-d '{\"network_identifier\":{\"blockchain\":\"iceroot\",\"network\":\"testnet\"}}'")

    def v_sync_proof(self):
        def fn(n, node):
            rc, out = node.run(self.SYNC_PROOF_CMD)
            raw = out.strip().splitlines()[-1] if out.strip() else ""
            try:
                import json
                d = json.loads(raw)
            except ValueError:
                self._vlog(f"!! The node API did not answer with JSON (exit {rc}): {out[-300:]}")
                return
            ss, meta = d.get("sync_status") or {}, d.get("metadata") or {}
            checks = [
                ("genesis hash matches", (d.get("genesis_block_identifier") or {}).get("hash") == ops.GENESIS),
                ("chain id 17668", meta.get("chain_id") == ops.CHAIN_ID),
                ("synced: true", ss.get("synced") is True),
                (f"current_index {ss.get('current_index')} >= target_index {ss.get('target_index')}",
                 isinstance(ss.get("current_index"), int) and isinstance(ss.get("target_index"), int)
                 and ss["current_index"] >= ss["target_index"]),
            ]
            port = int(self.vv["p2p"].get() or 17668)
            import socket
            try:
                socket.create_connection((n["host"], port), timeout=6).close()
                reach = True
            except OSError:
                reach = False
            checks.append((f"P2P port {port} reachable from this PC", reach))
            rc2, nid = node.run("heartwood config node-key --network testnet --show-node-id "
                                "--passphrase-file ~/heartwood-node.pass 2>/dev/null | tail -1")
            nid = nid.strip()
            for text, ok in checks:
                self._vlog(("[ OK ] " if ok else "[FAIL] ") + text)
            if re.fullmatch(r"[0-9a-f]{64}", nid):
                self.v_nodeid = nid
                self.cfg["validator"]["node_id"] = nid
                self._vlog(f"   node ID {nid}", "dim")
            self.v_proof = {"raw": raw, "time": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
                            "version": meta.get("software_version") or "", "ok": all(c[1] for c in checks)}
            if self.v_proof["ok"]:
                self._vlog(">> Sync proof valid. The Discord application on the right is ready to copy.", "ok")
                self.ui(self._v_auto, "synced")
            else:
                self._vlog("!! Not valid yet. Fix the failing lines (wait for sync, open the P2P port), then check again.")
            self.ui(self._v_render)
        self._v_task("Sync proof", fn)

    def v_doctor(self):
        def fn(n, node):
            rc, _ = node.run("heartwood doctor --network testnet --profile onboarding", on_line=self._vlog)
            self._vlog(f">> doctor finished (exit {rc})", "ok" if rc == 0 else "warn")
            self._vlog("   UNKNOWN on some checks, and WARN for an API on loopback only, are expected.", "dim")
        self._v_task("Doctor, onboarding profile", fn)

    def v_status(self):
        addr, name = self.vv["address"].get().strip(), self.vv["name"].get().strip().lower()
        if not addr and not name:
            messagebox.showwarning("Validator", "Fill in the validator account address (or name) first.", parent=self)
            return

        def fn(n, node):
            import json
            rc, out = node.run(ops.VALIDATOR_LIST)
            try:
                d = json.loads(out.strip().splitlines()[-1])
            except (ValueError, IndexError):
                last = (out.strip().splitlines() or [""])[-1][:300]
                self._vlog(f"!! No answer from /validator/list (exit {rc}). Is the relay running and synced? "
                           + (f"Answer: {last}" if last else ""))
                return
            items = d.get("validators") or d.get("list") or d.get("items") or (d if isinstance(d, list) else [])
            self._vlog(f"   {len(items)} validators registered on the testnet", "dim")
            me = next((v for v in items if v.get("address") == addr or (name and v.get("name") == name)), None)
            if not me:
                self._vlog("   Your validator is not registered yet. After the team sends the registration ROOT, "
                           "register it in the Desktop Wallet.", "warn")
                return
            rk = me.get("ranking") or {}
            w = int(rk.get("vote_weight") or 0) / 1e18
            self._vlog(f"[ OK ] registered as '{me.get('name')}' at height {me.get('registration_height')}, "
                       f"status {me.get('status')}")
            self._vlog(f"   round {rk.get('round')}: {'SEATED, rank ' + str(rk.get('rank')) if rk.get('seated') else 'not seated'}"
                       f", vote weight {w:,.2f} ROOT from {rk.get('voters', 0)} voters")
            keys = me.get("keys") or {}
            for k in ("consensus", "node"):
                if k in keys:
                    self._vlog(f"   {k} key {keys[k].get('key_id', '')[:16]}... since height {keys[k].get('since_height')}", "dim")
            if me.get("attestation"):
                self._vlog(f"[ OK ] online: forger attested in round {me['attestation'].get('round')}")
                self.ui(self._v_auto, "forger")
            else:
                self._vlog("   no attestation yet: the forger is not online (or not seated this round)", "warn")
            self.ui(self._v_auto, "registered")
        self._v_task("Validator status", fn)

    def _v_render(self):
        if not hasattr(self, "v_text"):
            return
        view = self.v_view.get()
        n = next((x for x in self.cfg["nodes"] if watch.node_name(x) == self.vv["node"].get()), None)
        host = n["host"] if n else "<node public address>"
        addr = self.vv["address"].get().strip() or "<validator account address tice1...>"
        name = self.vv["name"].get().strip()
        port = self.vv["p2p"].get().strip() or "17668"
        nid = self.v_nodeid or "<relay node id>"
        if view == self.V_VIEWS[0]:
            p = self.v_proof
            proof = (f"Sync proof ({p['time']}):\n{p['raw']}" if p else
                     "Sync proof: press Check sync proof, it is filled in here.")
            text = (f"IceRoot public testnet - validator application\n\n"
                    f"Validator account address: {addr}\n"
                    + (f"Validator name: {name}\n" if name else "")
                    + f"Node public address: {host}\nP2P port: {port}\n"
                    + (f"Node software: heartwood {p['version']}\n" if p and p.get("version") else "")
                    + f"\n{proof}\n")
        elif view == self.V_VIEWS[1]:
            nm = name or "<name>"
            text = (f"Validator portal: {self.PORTAL_URL}\n"
                    "Sign in with the wallet that holds the validator account. The signing identity owns\n"
                    "the profile; it shows as a Candidate until the on-chain registration is verified.\n"
                    "The portal does not apply for or reserve a seat: applications go through Discord.\n\n"
                    "PROFILE (My validator)\n"
                    f"- Name: {nm}  (use the same name as the on-chain registration)\n"
                    "- Tagline and short description (160 characters, plain text)\n"
                    "- Location or website (optional)\n"
                    "- Proposal in Markdown: About, Operations, Contributions, Reward policy\n"
                    "- Reward fields: sharing percentage, payout schedule, minimum payout\n"
                    "  (leave empty when they do not apply; portal fields are not an on-chain declaration,\n"
                    "  that is SHARE_DECLARE with a 25 ROOT surcharge)\n\n"
                    "CONTRIBUTIONS (My validator > Contributions > New contribution)\n"
                    "- One entry per piece of work: title, summary (240 characters), category,\n"
                    "  project link (optional), details in Markdown\n"
                    "- Categories: development, infrastructure, community, education, tools,\n"
                    "  security, ecosystem\n"
                    "- Answer: what you did, who can use it and how, where the result is\n"
                    "- Drafts stay private; publish the profile first, then the contributions\n"
                    "- Report vulnerabilities through the private security form before publishing\n\n"
                    "ON-CHAIN NAME (at registration in the Desktop Wallet)\n"
                    "- 1 to 20 lowercase letters a-z; no iceroot, heartwood, reserved or banned words\n"
                    "- A validator's name never moves; included in the registration (about 250 ROOT)\n"
                    "- Do not register a name separately first (NAME_REGISTER adds 125 ROOT)\n")
        elif view == self.V_VIEWS[2]:
            text = (f"# Forger setup by hand (public testnet). The tool does all of this for you:\n"
                    f"# start screen > Set up a forger node. Steps follow docs.iceroot.com/validators/start/.\n"
                    f"# The consensus key lives only on the forger host, on exactly one forger.\n\n"
                    f"# 1. Forger VPS: the relay guide's steps 1-4 only (user, firewall, verified download,\n"
                    f"#    join bundle). No open port: the forger has no listener.\n\n"
                    f"# 2. Copy the wallet's <name>-consensus.key to the forger (scp), then on the forger:\n"
                    f"cd ~/.config/heartwood/testnet && chmod 600 <name>-consensus.key\n"
                    f"heartwood key inspect --unlock <name>-consensus.key\n"
                    f"heartwood config forger --network testnet --address {addr} --consensus-keystore <name>-consensus.key\n"
                    f"# check: validators.json keyId = keys.consensus.key_id in /validator/list\n\n"
                    f"# 3. Relay app.json, relay profile, heartwood-p2p: forger's plain IP in remoteAccess\n"
                    f"#    \"remoteAccess\": [\"127.0.0.1\", \"::ffff:127.0.0.1\", \"::1\", \"10.90.0.2\"]\n"
                    f"#    then: heartwood restart relay --network testnet\n"
                    f"# 4. Forger app.json, forger profile, heartwood-forger:\n"
                    f"#    \"relays\": [{{\"address\": \"10.90.0.1\", \"port\": {port}, \"nodeId\": \"{nid}\"}}],\n"
                    f"#    \"localAddress\": \"10.90.0.2\"      (WireGuard addresses; plain IPs, no host names)\n\n"
                    f"# 5. First start of a validator that never signed (v0.1.0-testnet.5 and later):\n"
                    f"heartwood service install --role forger --network testnet \\\n"
                    f"  --passphrase-file \"$HOME/heartwood-forger.pass\" --never-signed {addr}\n"
                    f"systemctl --user daemon-reload && systemctl --user enable --now heartwood-testnet-forger.service\n\n"
                    f"# 6. After the first block, once this shows PASS with no warning:\n"
                    f"heartwood doctor --network testnet --check forger.signing-record --validator {addr}\n"
                    f"#    reinstall WITHOUT --never-signed and restart, well before the next slot:\n"
                    f"heartwood service install --role forger --network testnet --passphrase-file \"$HOME/heartwood-forger.pass\"\n"
                    f"systemctl --user daemon-reload && systemctl --user restart heartwood-testnet-forger.service\n"
                    f"heartwood status forger --network testnet\n\n"
                    f"# Warning 'the validator has no signing record' = step 5 was skipped. Never use\n"
                    f"# --never-signed for a validator that signed before; never edit or restore the record.\n")
        elif view == self.V_VIEWS[3]:
            text = ("# Upgrade order for a validator (heartwood v0.1.0-testnet.3 and later)\n"
                    "# Read the release announcement first: activation heights, store changes.\n"
                    "heartwood update --check --network testnet          # is a newer release out?\n\n"
                    "# Relay and forger on ONE host: one command, in the right order\n"
                    "heartwood update --network testnet --restart        # forger stopped first, relay synced, forger last\n\n"
                    "# Relay and forger on TWO hosts\n"
                    "heartwood stop forger --network testnet             # forger host: 1. forger first\n"
                    "heartwood update --network testnet --restart        # relay host:  2. new relay, waits for sync\n"
                    "heartwood update --network testnet --no-restart     # forger host: 3. new binary\n"
                    "heartwood start forger --network testnet            # forger host: 4. forger last\n\n"
                    "# When the announcement says the store changes: back up the database first\n"
                    "heartwood stop all --network testnet\n"
                    "cp -a ~/.local/share/heartwood/testnet/database ~/heartwood-db-backup\n"
                    "heartwood update --network testnet --yes\n"
                    "heartwood start all --network testnet --forger\n\n"
                    "# Undo the last update: heartwood update --network testnet --rollback\n"
                    "# Upgrading from testnet.2 or older: by hand once (Monitor > Upgrade does it).\n"
                    "# Install releases before their activation height. Missed slots are not punished;\n"
                    "# two forgers with one key are (jail + withheld rewards).\n")
        elif view == self.V_VIEWS[5]:
            text = ("Key backups - what to keep, where, and what never to restore\n\n"
                    "VALIDATOR ACCOUNT (Desktop Wallet)\n"
                    "- Recovery phrase on paper, kept offline in a safe place. It controls every account\n"
                    "  derived from it; there is no reset and a theft is never reversed.\n"
                    "- Optional: an encrypted wallet file (Save a wallet file) - still needs the password.\n"
                    "- Type the phrase only into the wallet when restoring. Never into a website, chat,\n"
                    "  form, this tool or a server.\n\n"
                    "CONSENSUS KEY (forger host)\n"
                    "- Keep an offline copy of the encrypted keystore file and its passphrase, separately.\n"
                    "- It may run on exactly ONE forger. Never start a second forger from a backup while the\n"
                    "  first one could still sign: two forgers with one key are jailed and lose rewards.\n"
                    "- The signing record moves together with the key when you move hosts.\n"
                    "  Never restore the signing record from a backup, never delete or edit it.\n"
                    "- Lost or exposed: rotate with --next-consensus-keystore (see the validator docs).\n\n"
                    "RELAY NODE KEY (relay host)\n"
                    "- A backup is optional: a lost node key is replaced at once\n"
                    "  (heartwood key new, heartwood config node-key --keystore <file>, restart the relay).\n"
                    "- After a replacement the node ID changes: update the forger's relays entry.\n\n"
                    "NO BACKUP NEEDED\n"
                    "- Chain database and index: rebuilt by syncing. Never restore an old database copy\n"
                    "  to fix a problem (only the documented upgrade rollback).\n\n"
                    "STORE BACKUPS\n"
                    "- Offline (USB stick or paper), at least two places, encrypted where possible.\n"
                    "- Not in cloud drives, e-mail, chat or screenshots.\n")
        else:
            text = ("Key rules (from the IceRoot validator docs)\n\n"
                    "- Account key: in the wallet only, never on a server. Consider a second key or multisig.\n"
                    "- Consensus key: on exactly one forger. Never start a standby forger with the same key.\n"
                    "- Node key: on the relay only (or the private relay behind sentries).\n"
                    "- Signing record: moves with the consensus key. Never restore it from a backup,\n"
                    "  never delete or edit it to get past a refusal.\n"
                    "- Key files, validators.json and node-key.json readable only by the node's user.\n"
                    "- One validator per operator: more than one loses the mainnet seat, no exception.\n"
                    "- Node API (17669) and indexer (17670) never open to the internet.\n")
        self.v_text.delete("1.0", "end")
        self.v_text.insert("1.0", text)
        if hasattr(self, "b_vopen"):
            self.b_vopen.config(text="Open portal" if view == self.V_VIEWS[1] else "Open Discord")

    def _v_open(self):
        webbrowser.open(self.PORTAL_URL if self.v_view.get() == self.V_VIEWS[1] else "https://discord.gg/aXBJrTGyZH")

    def v_copy(self):
        text = self.v_text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        self.l_vtask.config(text=f"Copied: {self.v_view.get()} ({len(text.splitlines())} lines)")

    def copy_out(self):
        self.clipboard_clear()
        self.clipboard_append(self.out.get("1.0", "end-1c"))
        self.l_task.config(text="Output copied")

    def _quit_all(self):
        if self.setup_running and not messagebox.askyesno(
                "Setup running", "Setup is still running. Close anyway?\nYou can run Start setup again later: "
                "every step is safe to repeat and the node key is never overwritten.", parent=self):
            return
        if self.setup_stop:
            self.setup_stop.set()
        if self.stop_logs is not None:
            self.stop_logs.set()
        if self.node:
            self.node.close()
        self.watcher.stop()
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                pass
        self.destroy()


class HistoryWindow(tk.Toplevel):
    """Chart of a node's recorded status checks: relay up/down, height, peers."""
    RANGES = (("24 hours", 86400), ("7 days", 7 * 86400), ("30 days", 30 * 86400))

    def __init__(self, app, node):
        super().__init__(app)
        self.node = node
        self.title(f"History - {watch.node_name(node)}")
        self.configure(bg=C["panel"])
        self.geometry("900x560")
        self.minsize(640, 440)
        self.span = 86400
        top = ttk.Frame(self, style="Panel.TFrame", padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text=watch.node_name(node), style="H.TLabel").pack(side="left")
        self.btns = {}
        for label, sec in reversed(self.RANGES):
            b = ttk.Button(top, text=label, style="Back.TButton", command=lambda s=sec: self.set_span(s))
            b.pack(side="right", padx=2)
            self.btns[sec] = b
        self.l_sum = ttk.Label(self, text="", style="Panel.TLabel", padding=(14, 0))
        self.l_sum.pack(fill="x")
        self.cv = tk.Canvas(self, bg=C["panel"], highlightthickness=0)
        self.cv.pack(fill="both", expand=True, padx=8, pady=(4, 10))
        self.cv.bind("<Configure>", lambda _e: self.draw())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.set_span(86400)

    def set_span(self, sec):
        self.span = sec
        for s, b in self.btns.items():
            b.configure(style="Accent.TButton" if s == sec else "Back.TButton")
        self.draw()

    def draw(self):
        cv = self.cv
        cv.delete("all")
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 50:
            return
        now = time.time()
        t0 = now - self.span
        rows = watch.load(self.node, since=t0)
        sm = watch.summary(rows)
        if not rows:
            self.l_sum.config(text="")
            cv.create_text(W / 2, H / 2, fill=C["mute"], font=FONT, justify="center", text=(
                "No history for this range yet.\n\nEvery status check is recorded: Refresh status, Connect, "
                "and the background checks\n(Alerts and tray...) while the tool runs."))
            return
        hs = f"height {sm['height_from']} to {sm['height_to']}" if sm.get("height_to") is not None else ""
        self.l_sum.config(text=f"Relay up {sm['uptime']:.1f}% of {sm['checks']} checks  |  {hs}  |  last check "
                               f"{time.strftime('%d.%m. %H:%M', time.localtime(sm['last']))}")
        L, R = 64, 16
        pw = W - L - R

        def X(ts):
            return L + (ts - t0) / self.span * pw
        # time axis labels
        fmt = "%H:%M" if self.span <= 86400 else "%d.%m."
        for i in range(7):
            ts = t0 + i * self.span / 6
            x = X(ts)
            cv.create_line(x, 14, x, H - 26, fill=C["grid"])
            cv.create_text(x, H - 14, text=time.strftime(fmt, time.localtime(ts)), fill=C["mute"],
                           font=(FONT[0], 8))
        # panel 1: relay strip
        y1, y2 = 26, 52
        cv.create_text(8, (y1 + y2) / 2, text="Relay", anchor="w", fill=C["ink"], font=(FONT[0], 9, "bold"))
        cv.create_rectangle(L, y1, L + pw, y2, fill=C["strip"], outline="")
        gap = max(600, self.span / 300)
        for a, b in zip(rows, rows[1:] + [None]):
            end = min(b["ts"], a["ts"] + gap) if b else min(now, a["ts"] + gap)
            col = C["ok"] if a["active"] else C["brick"]
            cv.create_rectangle(X(a["ts"]), y1, max(X(end), X(a["ts"]) + 1), y2, fill=col, outline="")

        def line_panel(top, bot, title, series, colors, legend):
            vals = [v for s in series for v in s if v is not None]
            cv.create_text(8, top + 6, text=title, anchor="w", fill=C["ink"], font=(FONT[0], 9, "bold"))
            cv.create_line(L, bot, L + pw, bot, fill=C["rule"])
            if not vals:
                cv.create_text(L + pw / 2, (top + bot) / 2, text="no data", fill=C["mute"], font=(FONT[0], 9))
                return
            lo, hi = min(vals), max(vals)
            if hi == lo:
                lo, hi = lo - 1, hi + 1

            def Y(v):
                return bot - (v - lo) / (hi - lo) * (bot - top - 18) - 4
            for v in (lo, hi):
                cv.create_text(L + 4, Y(v) - 8, text=str(int(v)), anchor="w", fill=C["mute"], font=(FONT[0], 8))
            for s, col in zip(series, colors):
                pts = []
                for r, v in zip(rows, s):
                    if v is None:
                        if len(pts) >= 4:
                            cv.create_line(*pts, fill=col, width=2)
                        pts = []
                        continue
                    pts += [X(r["ts"]), Y(v)]
                if len(pts) >= 4:
                    cv.create_line(*pts, fill=col, width=2)
                elif len(pts) == 2:
                    cv.create_oval(pts[0] - 2, pts[1] - 2, pts[0] + 2, pts[1] + 2, fill=col, outline="")
            x = L + pw
            for name, col in reversed(legend):
                cv.create_text(x, top + 6, text=name, anchor="e", fill=col, font=(FONT[0], 9))
                x -= 9 * len(name) + 14
        mid = 70 + (H - 26 - 70) * 0.55
        line_panel(70, mid, "Height", [[r["netheight"] for r in rows], [r["height"] for r in rows]],
                   [C["net"], C["ink"]], [("node", C["ink"]), ("network", C["net_l"])])
        line_panel(mid + 16, H - 30, "Peers", [[r["peers_ok"] for r in rows]], [C["ok"]],
                   [("responsive peers", C["ok"])])


def selftest():
    """Used by the release build: exit 0 when the bundled program has everything it needs."""
    problems = []
    for f in ("heartwood-health.sh", "icon.ico"):
        if not (ops.HERE / f).exists():
            problems.append("missing " + f)
    if pystray is None and ops.is_windows():
        problems.append("pystray/pillow not importable")
    try:
        k = ops.Ed25519PrivateKey.generate()
        assert ops.paramiko.__version__
        assert k.public_key()
    except Exception as e:  # noqa: BLE001
        problems.append(f"crypto: {e}")
    if ops.is_windows():
        try:
            assert draft.unseal(draft.seal({"pw1": "selftest ž"})) == {"pw1": "selftest ž"}
        except Exception as e:  # noqa: BLE001
            problems.append(f"dpapi: {e!r}")
    try:
        r = tk.Tk()
        r.destroy()
    except Exception as e:  # noqa: BLE001
        problems.append(f"tk: {e}")
    (ops.app_dir() / "selftest.txt").write_text("\n".join(problems) or "ok", encoding="utf-8")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    if ops.is_windows():
        try:  # sharp text at 125 % / 150 % display scaling
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    App().mainloop()
