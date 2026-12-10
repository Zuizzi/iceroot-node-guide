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

VERSION = "1.0"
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
        self._style()
        self._build()
        self.after(100, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._quit)
        if self.cfg.get("host") and self.cfg.get("user") and Path(self.cfg["key"]).exists():
            self.after(300, lambda: self.task(self._t_status, "Connecting"))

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

    def _build(self):
        top = ttk.Frame(self, padding=(16, 12, 16, 6))
        top.pack(fill="x")
        ttk.Label(top, text="IceRoot Node Tool", style="Title.TLabel").pack(side="left")
        ttk.Label(top, text="heartwood testnet relay", foreground=C["mute"]).pack(side="left", padx=10, pady=(6, 0))
        ttk.Label(top, text="Unofficial community tool by Zuizzi. Not affiliated with IceRoot.",
                  foreground=C["mute"], font=(FONT[0], 9)).pack(side="right", pady=(6, 0))

        # connection
        con = ttk.Frame(self, style="Panel.TFrame", padding=12)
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
        st = ttk.Frame(self, style="Panel.TFrame", padding=(12, 8))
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
        body = ttk.Frame(self, padding=(16, 8, 16, 0))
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
        foot = ttk.Frame(self, padding=(16, 4, 16, 8))
        foot.pack(fill="x")
        ttk.Label(foot, text=f"v{VERSION}  |  Unofficial community tool by Zuizzi, not affiliated with or "
                  f"endorsed by IceRoot  |  settings: {ops.app_dir()}", foreground=C["mute"],
                  font=(FONT[0], 8)).pack(side="left")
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

    def copy_out(self):
        self.clipboard_clear()
        self.clipboard_append(self.out.get("1.0", "end-1c"))
        self.l_task.config(text="Output copied")

    def _quit(self):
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
