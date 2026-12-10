"""IceRoot Node Tool - control panel for a heartwood testnet relay on a VPS.

Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.
"""
import queue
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

VERSION = "1.1"
TOOL_REPO = "Zuizzi/iceroot-node-guide"
C = {"bg": "#f4f2ef", "panel": "#ffffff", "ink": "#141210", "mute": "#6b645d", "rule": "#d8d3cc",
     "brick": "#c8371e", "ok": "#2d7a4c", "warn": "#b7791f", "term": "#151311", "termink": "#e9e5df"}
FONT = ("Segoe UI", 10) if ops.is_windows() else ("DejaVu Sans", 10)
MONO = ("Consolas", 10) if ops.is_windows() else ("DejaVu Sans Mono", 9)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("IceRoot Node Tool")
        self.configure(bg=C["bg"])
        self.minsize(1000, 680)
        self.geometry("1180x740")
        self.cfg = ops.load_config()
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
        self.monitor_started = False
        self._style()
        foot = ttk.Frame(self, padding=(16, 4, 16, 8))
        foot.pack(side="bottom", fill="x")
        ttk.Label(foot, text=f"v{VERSION}  |  Unofficial community tool by Zuizzi, not affiliated with or "
                  f"endorsed by IceRoot  |  settings: {ops.app_dir()}", foreground=C["mute"],
                  font=(FONT[0], 8)).pack(side="left")
        self.screens = {}
        for name in ("home", "monitor", "setup"):
            self.screens[name] = ttk.Frame(self)
        self._build_home(self.screens["home"])
        self._build(self.screens["monitor"])
        self._build_setup(self.screens["setup"])
        self.after(100, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self.show("home")
        threading.Thread(target=self._t_tool_update, daemon=True).start()

    def show(self, name):
        for n, f in self.screens.items():
            if n != name:
                f.pack_forget()
        self.screens[name].pack(fill="both", expand=True)
        if name == "monitor":
            self.v_host.set(self.cfg.get("host", ""))
            self.v_port.set(str(self.cfg.get("port", 22)))
            self.v_user.set(self.cfg.get("user", ""))
            self._key_label()
            self._refresh_buttons()
            if not self.monitor_started and self.cfg.get("host") and self.cfg.get("user") \
                    and Path(self.cfg["key"]).exists():
                self.after(200, lambda: self.task(self._t_status, "Connecting"))
            self.monitor_started = True

    # ------------------------------------------------------------ look
    def _style(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", font=FONT, background=C["bg"], foreground=C["ink"])
        s.configure("TFrame", background=C["bg"])
        s.configure("Panel.TFrame", background=C["panel"])
        s.configure("TLabel", background=C["bg"])
        s.configure("Panel.TLabel", background=C["panel"])
        s.configure("Mute.TLabel", background=C["panel"], foreground=C["mute"], font=(FONT[0], 9))
        s.configure("Val.TLabel", background=C["panel"], font=(FONT[0], 11, "bold"))
        s.configure("H.TLabel", background=C["panel"], font=(FONT[0], 10, "bold"))
        s.configure("Title.TLabel", font=(FONT[0], 17, "bold"))
        s.configure("TButton", padding=(10, 4), background=C["panel"], bordercolor="#bdb6ad",
                    lightcolor=C["panel"], darkcolor=C["panel"], relief="solid", borderwidth=1)
        s.map("TButton", background=[("disabled", C["bg"]), ("active", "#ebe7e1")],
              foreground=[("disabled", "#a9a29a")])
        s.configure("Accent.TButton", background=C["ink"], foreground="#ffffff", bordercolor=C["ink"])
        s.map("Accent.TButton", background=[("disabled", "#cfcac3"), ("active", "#2c2824")])
        s.configure("Danger.TButton", foreground=C["brick"], bordercolor=C["brick"],
                    font=(FONT[0], 10, "bold"))
        s.map("Danger.TButton", background=[("active", "#fbeae6")])
        s.configure("TEntry", fieldbackground="#ffffff", bordercolor=C["rule"], padding=4)
        s.configure("TCheckbutton", background=C["panel"])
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
        ttk.Label(top, text="Monitor IceRoot Node", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="heartwood testnet relay", foreground=C["mute"]).pack(side="left", padx=10, pady=(6, 0))
        ttk.Label(top, text="Unofficial community tool by Zuizzi. Not affiliated with IceRoot.",
                  foreground=C["mute"], font=(FONT[0], 9)).pack(side="right", pady=(6, 0))

        # connection
        con = ttk.Frame(M, style="Panel.TFrame", padding=12)
        con.pack(fill="x", padx=16)
        self.v_host = tk.StringVar(value=self.cfg.get("host", ""))
        self.v_port = tk.StringVar(value=str(self.cfg.get("port", 22)))
        self.v_user = tk.StringVar(value=self.cfg.get("user", ""))
        for i, (lab, var, w) in enumerate((("VPS IP / host", self.v_host, 20), ("Port", self.v_port, 6),
                                           ("Username", self.v_user, 14))):
            ttk.Label(con, text=lab, style="Mute.TLabel").grid(row=0, column=i, sticky="w", padx=(0, 10))
            ttk.Entry(con, textvariable=var, width=w).grid(row=1, column=i, sticky="w", padx=(0, 10))
        bf = ttk.Frame(con, style="Panel.TFrame")
        bf.grid(row=1, column=3, sticky="w", padx=(6, 0))
        self.b_keysetup = ttk.Button(bf, text="Set up key login", command=self.setup_key)
        self.b_connect = ttk.Button(bf, text="Connect", style="Accent.TButton",
                                    command=lambda: self.task(self._t_status, "Connecting"))
        self.b_term = ttk.Button(bf, text="Open SSH terminal", command=self.open_terminal)
        for b in (self.b_keysetup, self.b_connect, self.b_term):
            b.pack(side="left", padx=(0, 6))
        self.l_key = ttk.Label(con, text="", style="Mute.TLabel")
        self.l_key.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))
        self._key_label()

        # status strip
        st = ttk.Frame(M, style="Panel.TFrame", padding=(12, 8))
        st.pack(fill="x", padx=16, pady=(8, 0))
        self.stat = {}
        for i, (k, lab) in enumerate((("relay", "Relay"), ("sync", "Sync"), ("peers", "Peers"),
                                      ("version", "Version"), ("latest", "Latest release"),
                                      ("server", "Server"))):
            f = ttk.Frame(st, style="Panel.TFrame")
            f.grid(row=0, column=i, sticky="nw", padx=(0, 14))
            st.columnconfigure(i, weight=1)
            ttk.Label(f, text=lab, style="Mute.TLabel").pack(anchor="w")
            v = ttk.Label(f, text="-", style="Val.TLabel")
            v.pack(anchor="w")
            sub = ttk.Label(f, text="", style="Mute.TLabel", wraplength=150)
            sub.pack(anchor="w")
            self.stat[k] = (v, sub)

        # body: actions + output
        body = ttk.Frame(M, padding=(16, 8, 16, 0))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body, style="Panel.TFrame", padding=(12, 6, 12, 12))
        left.pack(side="left", fill="y")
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
        for tag, col in (("ok", "#7ad19c"), ("bad", "#ff8a73"), ("warn", "#f0c36b"),
                         ("me", "#9fb7ff"), ("dim", "#8f877e")):
            self.out.tag_configure(tag, foreground=col)
        self._refresh_buttons()
        self.log("Fill in the VPS address and username, then Set up key login (once) and Connect.", "dim")

    # ------------------------------------------------------------ helpers
    def _key_label(self):
        k = Path(self.cfg["key"])
        self.l_key.config(text=f"SSH key: {k}" + ("" if k.exists() else "  (not created yet)"))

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

    def _refresh_buttons(self):
        connected = self.node is not None and self.node.alive()
        for b in self.actions:
            b.state(["!disabled"] if connected and not self.busy else ["disabled"])
        if self.stop_logs is not None:
            self.b_logs.state(["!disabled"])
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
        rc, out = n.run(ops.STATUS)
        d = ops.parse_status(out)
        self.installed = ops.parse_version(d.get("version"))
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
        rc, _ = n.run(ops.LOGS, on_line=self.log, stop=stop)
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
            self.b_logs.config(text="Live logs")
            self._refresh_buttons()
            return
        self.stop_logs = threading.Event()
        self.b_logs.config(text="Stop live logs")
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
            self.b_logs.config(text="Live logs")
            self._refresh_buttons()

    def restart(self):
        if messagebox.askyesno("Restart relay", "Restart the relay service now?\n"
                               "It is offline for a few seconds.", parent=self):
            self.task(self._t_script, "Restarting relay", ops.RESTART)

    def upgrade(self):
        rel = self.latest
        if not rel:
            return
        bk = self.v_backup.get()
        if not messagebox.askyesno(
                "Upgrade heartwood",
                f"Upgrade from {self.installed} to {rel['tag']}?\n\n"
                "Read the release notes first: they say if a database backup or extra steps are needed.\n\n"
                "The tool will download the release, check the signing key, signature and checksum, "
                "stop the relay, " + ("back up the database, " if bk else "") +
                "install the new binary, start the relay, and roll back automatically if it does not start.",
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
        ttk.Label(wrap, text="Set up and look after a heartwood testnet relay on your VPS.",
                  foreground=C["mute"], font=(FONT[0], 11)).pack(anchor="w", pady=(2, 26))
        row = ttk.Frame(wrap)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1, uniform="t")
        row.columnconfigure(1, weight=1, uniform="t")
        self._tile(row, 0, "setup", "Set up new IceRoot Node",
                   "Turns a fresh Ubuntu 24.04 VPS into a running, verified relay: updates, user, "
                   "firewall, download with signature check, node key, service and health check. "
                   "About 10 minutes, no typing in a terminal.",
                   "Start setup", lambda: self.show("setup"))
        self._tile(row, 1, "monitor", "Monitor IceRoot Node",
                   "Status, sync and peers at a glance. Health check, live logs, restart, verified "
                   "upgrades, Ubuntu updates, key backup and database reset.",
                   "Open monitor", lambda: self.show("monitor"))
        self.l_last = ttk.Label(wrap, text="", foreground=C["mute"])
        self.l_last.pack(anchor="w", pady=(22, 0))
        if self.cfg.get("host") and self.cfg.get("user"):
            self.l_last.config(text=f"Last node: {self.cfg['user']}@{self.cfg['host']}:{self.cfg.get('port', 22)}")
        self.l_update = tk.Label(wrap, text="", bg=C["bg"], fg=C["brick"], cursor="hand2", font=(FONT[0], 10))
        self.l_update.pack(anchor="w", pady=(6, 0))
        ttk.Label(wrap, text="Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.",
                  foreground=C["mute"], font=(FONT[0], 9)).pack(side="bottom", anchor="w")
        links = ttk.Frame(wrap)
        links.pack(side="bottom", anchor="w", pady=(0, 10))
        for text, url in (("Web guide", "https://zuizzi.github.io/iceroot-node-guide/"),
                          ("PDF guide", f"https://github.com/{TOOL_REPO}/raw/main/IceRoot-Testnet-Node-Guide.pdf"),
                          ("Official IceRoot docs", "https://docs.iceroot.com/network/run-a-testnet-node/"),
                          ("Source and updates", f"https://github.com/{TOOL_REPO}")):
            lab = tk.Label(links, text=text, bg=C["bg"], fg=C["ink"], cursor="hand2",
                           font=(FONT[0], 10, "underline"))
            lab.pack(side="left", padx=(0, 18))
            lab.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))

    def _tile(self, parent, col, kind, title, text, button, cmd):
        outer = tk.Frame(parent, bg=C["rule"], padx=1, pady=1, cursor="hand2")
        outer.grid(row=0, column=col, sticky="nsew", padx=(0, 18) if col == 0 else (0, 0))
        t = tk.Frame(outer, bg=C["panel"], padx=24, pady=22)
        t.pack(fill="both", expand=True)
        cv = tk.Canvas(t, width=56, height=56, bg=C["panel"], highlightthickness=0)
        cv.pack(anchor="w")
        if kind == "setup":
            cv.create_oval(4, 4, 52, 52, outline=C["brick"], width=3)
            cv.create_line(28, 16, 28, 40, fill=C["brick"], width=4)
            cv.create_line(16, 28, 40, 28, fill=C["brick"], width=4)
        else:
            cv.create_rectangle(4, 8, 52, 48, outline=C["ink"], width=3)
            cv.create_line(10, 32, 19, 32, 24, 18, 31, 40, 36, 28, 46, 28, fill=C["ok"], width=3)
        ttk.Label(t, text=title, style="TileT.TLabel").pack(anchor="w", pady=(14, 6))
        ttk.Label(t, text=text, style="TileD.TLabel", wraplength=420, justify="left").pack(anchor="w")
        b = ttk.Button(t, text=button, style="Accent.TButton", command=cmd)
        b.pack(anchor="w", pady=(18, 0))

        def enter(_e):
            outer.config(bg=C["brick"] if kind == "setup" else C["ink"])

        def leave(_e):
            outer.config(bg=C["rule"])
        for w in (outer, t, cv):
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<Button-1>", lambda _e: cmd())

    def _t_tool_update(self):
        import json
        import urllib.request
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{TOOL_REPO}/releases/latest",
                                         headers={"User-Agent": ops.APP})
            with urllib.request.urlopen(req, timeout=10) as r:
                rel = json.loads(r.read().decode())
            tag = rel.get("tag_name", "").lstrip("v")
            if tag and ops.is_newer(tag + ".0" * (2 - tag.count(".")), VERSION + ".0" * (2 - VERSION.count("."))):
                self.ui(self._show_tool_update, tag, rel.get("html_url", ""))
        except Exception:  # noqa: BLE001  offline or no release: stay quiet
            pass

    def _show_tool_update(self, tag, url):
        self.l_update.config(text=f"Tool version {tag} is available (you have {VERSION}). Open download page")
        self.l_update.bind("<Button-1>", lambda _e: webbrowser.open(url))

    # ------------------------------------------------------------ setup screen
    def _build_setup(self, S):
        top = ttk.Frame(S, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        self.b_setup_back = ttk.Button(top, text="< Start", style="Back.TButton", command=lambda: self.show("home"))
        self.b_setup_back.pack(side="left", padx=(0, 12), pady=(4, 0))
        ttk.Label(top, text="Set up new IceRoot Node", style="Title.TLabel").pack(side="left")
        body = ttk.Frame(S, padding=(16, 4, 16, 0))
        body.pack(fill="both", expand=True)

        form = ttk.Frame(body, style="Panel.TFrame", padding=14)
        form.pack(side="left", fill="y")
        self.sv = {k: tk.StringVar() for k in ("host", "port", "rootpw", "user", "pw1", "pw2")}
        self.sv["port"].set("22")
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
        field("SSH port", "port", width=8)
        field("Root password", "rootpw", show="•",
              hint="From your VPS provider. Used for the first steps only, not stored. "
                   "Leave empty if the tool's key is already on root.")
        ttk.Label(form, text="New user for the node", style="H.TLabel").pack(anchor="w", pady=(14, 0))
        field("Username", "user")
        field("Password", "pw1", show="•",
              hint="For sudo and for logging in from Termius. Save it in your password manager.")
        field("Repeat password", "pw2", show="•")
        self.v_harden = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="Key login only after setup", variable=self.v_harden).pack(anchor="w", pady=(14, 0))
        ttk.Label(form, text="Turns off SSH password logins (safer). Termius then needs the tool's key, "
                  "or use your provider's console.", style="Hint.TLabel", wraplength=270,
                  justify="left").pack(anchor="w")
        bf = ttk.Frame(form, style="Panel.TFrame")
        bf.pack(anchor="w", fill="x", pady=(16, 0))
        self.b_sstart = ttk.Button(bf, text="Start setup", style="Accent.TButton", command=self.start_setup)
        self.b_sstart.pack(side="left")
        self.b_sretry = ttk.Button(bf, text="Retry failed step", command=self.retry_setup)
        self.b_sretry.pack(side="left", padx=6)
        self.b_sstop = ttk.Button(bf, text="Stop", command=self.stop_setup)
        self.b_sstop.pack(side="left")

        mid = ttk.Frame(body, style="Panel.TFrame", padding=(14, 12))
        mid.pack(side="left", fill="y", padx=(10, 0))
        ttk.Label(mid, text="Steps", style="H.TLabel").pack(anchor="w", pady=(0, 6))
        self.step_rows = []
        names = [t for _i, t, _f in setup.Setup({"harden": True}, None, None, None).steps]
        for i, name in enumerate(names):
            f = ttk.Frame(mid, style="Panel.TFrame")
            f.pack(anchor="w", fill="x")
            ic = tk.Label(f, text="○", bg=C["panel"], fg="#b3aca4", width=2, font=(FONT[0], 11))
            ic.pack(side="left")
            lb = tk.Label(f, text=name, bg=C["panel"], fg=C["mute"], font=FONT, anchor="w")
            lb.pack(side="left")
            self.step_rows.append((f, ic, lb))
        self.l_result = ttk.Label(mid, text="", style="Panel.TLabel", wraplength=250, justify="left")
        self.l_result.pack(anchor="w", pady=(12, 4))
        self.s_after = []
        for text, cmd in (("Save node key...", lambda: self.setup_download("node.key")),
                          ("Save passphrase...", lambda: self.setup_download("pass")),
                          ("Save setup report...", self.save_report),
                          ("Open monitor", self.setup_to_monitor)):
            b = ttk.Button(mid, text=text, width=24, command=cmd,
                           style="Accent.TButton" if text == "Open monitor" else "TButton")
            b.pack(anchor="w", pady=2)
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
        for tag, col in (("ok", "#7ad19c"), ("bad", "#ff8a73"), ("warn", "#f0c36b"), ("me", "#9fb7ff"),
                         ("dim", "#8f877e")):
            self.sout.tag_configure(tag, foreground=col)
        self._setup_buttons()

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
        f, ic, lb = self.step_rows[i]
        sym, col, tcol = {"run": ("◐", C["warn"], C["ink"]), "ok": ("✓", C["ok"], C["ink"]),
                          "fail": ("✗", C["brick"], C["brick"]), "todo": ("○", "#b3aca4", C["mute"]),
                          "skip": ("-", "#b3aca4", "#b3aca4")}[st]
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
        return dict(host=v["host"], port=port, root_password=self.sv["rootpw"].get(), user=v["user"],
                    user_password=self.sv["pw1"].get(), key=self.cfg["key"], harden=self.v_harden.get())

    def start_setup(self):
        try:
            p = self._setup_params()
            eng = setup.Setup(p, self._slog, lambda i, st: self.ui(self._step_state, i, st), self._ask_trust_blocking)
            eng.validate()
        except setup.SetupError as e:
            messagebox.showwarning("Set up new node", str(e), parent=self)
            return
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
                f.pack(anchor="w", fill="x")
                self._step_state(i, "todo")
            else:
                f.pack_forget()
        self.sout.delete("1.0", "end")
        self.l_result.config(text="")
        self._run_setup(0)

    def retry_setup(self):
        if self.engine and self.setup_failed is not None:
            try:
                fresh = self._setup_params()
            except setup.SetupError as e:
                messagebox.showwarning("Set up new node", str(e), parent=self)
                return
            self.engine.p.update(root_password=fresh["root_password"], user_password=fresh["user_password"])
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
            self.cfg.update(host=eng.p["host"], port=eng.p["port"], user=eng.p["user"], key=eng.p["key"])
            ops.save_config(self.cfg)
            self.l_last.config(text=f"Last node: {eng.p['user']}@{eng.p['host']}:{eng.p['port']}")
            self.l_stask.config(text="Setup complete. Save the key backup, then open the monitor.")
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

    def copy_out(self):
        self.clipboard_clear()
        self.clipboard_append(self.out.get("1.0", "end-1c"))
        self.l_task.config(text="Output copied")

    def _quit(self):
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
        self.destroy()


if __name__ == "__main__":
    if ops.is_windows():
        try:  # sharp text at 125 % / 150 % display scaling
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            pass
    App().mainloop()
