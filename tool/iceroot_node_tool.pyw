"""Slotwatch for Windows - look after a heartwood testnet relay and forger.

Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.

The screens are web pages (ui/) in a window of Microsoft's WebView2, the same ones as in the Android app. core.py is behind
them and node_web.py hands them over. This file is the rest: the window, the tray, notifications and Start with Windows.
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import node_ops as ops  # noqa: E402
import node_draft as draft  # noqa: E402
import node_update as upd  # noqa: E402
import node_web as web  # noqa: E402

try:  # tray icon and notifications; the app works without them
    import pystray
    from PIL import Image, ImageDraw
except Exception:  # noqa: BLE001
    pystray = None

VERSION = "2.7.0"
NAME = "Slotwatch"
GONE = 90                   # seconds without a call after which a page in a browser counts as closed
COLORS = {"dark": "#062536", "light": "#E8F3F7"}
WINDOWS = ops.is_windows()


def log(text):
    """Kept for bug reports: the packaged app has no console."""
    try:
        f = ops.app_dir() / "app.log"
        if f.exists() and f.stat().st_size > 200_000:
            f.replace(f.with_suffix(".old.log"))
        with open(f, "a", encoding="utf-8") as out:
            out.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


class Host:
    """What core.py asks of the PC."""
    desktop = True
    _seal, _unseal = staticmethod(draft.seal), staticmethod(draft.unseal)      # Windows' own; core.py puts its calls in their place

    def __init__(self, app):
        self.app = app

    def version(self):
        return VERSION

    def seal(self, text):
        sealed = self._seal(json.loads(text))
        if sealed is None:
            raise OSError("none on this system")
        return sealed

    def unseal(self, text):
        return json.dumps(self._unseal(text))

    def notify(self, level, title, text):
        self.app.notify(title, text)

    def work(self, label):
        pass

    def watch(self, on, minutes, checks):
        self.app.plan(minutes if on and checks else 0)

    def autostart(self, on):
        set_autostart(on)

    def can_install(self):
        return upd.install_type() == "installed"

    def install(self, path):
        upd.run_installer(path)
        time.sleep(.8)
        self.app.quit(True)


# ---------------------------------------------------------------- Windows

def startup_file():
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/Startup/IceRoot Node Tool.cmd"


def set_autostart(on):
    if not WINDOWS:
        return
    f, exe = startup_file(), Path(sys.executable)
    if not on:
        f.unlink(missing_ok=True)
    elif getattr(sys, "frozen", False):
        f.write_text(f'@start "" "{exe}" --tray\r\n', encoding="utf-8")
    else:
        pyw = exe.with_name("pythonw.exe") if exe.name.lower() == "python.exe" else exe
        f.write_text(f'@start "" "{pyw}" "{Path(__file__).resolve()}" --tray\r\n', encoding="utf-8")


def has_webview():
    """Is Microsoft's WebView2 there? Windows 11 has it, and Windows 10 gets it with Edge."""
    if not WINDOWS:
        return False
    import winreg
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key),
                       (winreg.HKEY_CURRENT_USER, "Software\\" + key)):
        try:
            with winreg.OpenKey(root, path) as k:
                if winreg.QueryValueEx(k, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


class Single:
    """One running app for each user. A second start brings the first one's window back."""

    def __init__(self, name="Local\\IceRootNodeTool.show"):
        import ctypes
        from ctypes import wintypes
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateEventW.restype, k.CreateEventW.argtypes = wintypes.HANDLE, (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        k.SetEvent.argtypes, k.WaitForSingleObject.argtypes = (wintypes.HANDLE,), (wintypes.HANDLE, wintypes.DWORD)
        self.h = k.CreateEventW(None, False, False, name)
        self.first = ctypes.get_last_error() != 183     # ERROR_ALREADY_EXISTS

    def call_first(self):
        self.k.SetEvent(self.h)

    def wait(self, fn):
        def loop():
            while self.k.WaitForSingleObject(self.h, 0xFFFFFFFF) == 0:
                fn()
        threading.Thread(target=loop, daemon=True).start()


def title_bar(window, dark):
    """The color of the window's frame follows the app's theme (Windows 10 and 11)."""
    try:
        import ctypes
        val = ctypes.c_int(int(dark))
        hwnd = ctypes.c_void_p(window.native.Handle.ToInt64())
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        user = ctypes.windll.user32         # a frame that is on the screen already is drawn again only when it changes its state
        user.GetForegroundWindow.restype = ctypes.c_void_p
        front = int(user.GetForegroundWindow() == hwnd.value)
        for active in (1 - front, front):
            user.SendMessageW(hwnd, 0x86, ctypes.c_void_p(active), ctypes.c_void_p(0))      # WM_NCACTIVATE
    except Exception as e:  # noqa: BLE001
        log(f"title bar: {e}")


# ---------------------------------------------------------------- the app

class App:
    def __init__(self, port=web.PORT, key=None):
        import core
        self.window = self.small = self.tray = self.webview = None
        self.minutes, self.replan, self.told, self.quitting, self.asking = 0, threading.Event(), False, False, False
        self.core = core.Core(os.environ.get("APPDATA") or Path.home() / ".config", Host(self))
        self.cfg = self.core.cfg
        self.dark = self.cfg["theme"] != "light"
        self.server = web.Server(self.core.call, self.native, port, key).start()
        self.core.start()
        threading.Thread(target=self._checks, daemon=True).start()

    # ------------------------------------------------------------ checks in the background
    def plan(self, minutes):
        """Called by core.py when the alerts or the countdown change."""
        self.minutes = minutes
        self.replan.set()
        threading.Thread(target=self._mini, daemon=True).start()

    def _checks(self):
        while True:
            self.replan.clear()
            if not self.replan.wait(self.minutes * 60 if self.minutes else None) and self.minutes:
                try:
                    self.core.background_check()
                except Exception as e:  # noqa: BLE001 - the next check tries again
                    log(f"check: {e}")
                self._icon()

    def alerts(self):
        return bool(self.cfg["alerts"].get("enabled"))

    # ------------------------------------------------------------ what the page asks of the window
    def native(self, name, args):
        if name == "open" and str(args[0]).startswith("https://"):
            webbrowser.open(args[0])
        elif name == "save":
            return {"download": self.server.offer(args[0], args[1])}
        elif name == "picked":
            return json.loads(self.core.call("picked", json.dumps({"field": args[0], "name": args[1], "path": web.private_copy(base64.b64decode(args[2]))})))
        elif name == "bars":
            self.dark = args[0]
            for w in (self.window, self.small):
                if w:
                    title_bar(w, args[0])
        elif name == "show":
            self.show()
        return None

    def notify(self, title, text):
        if self.tray:
            try:
                self.tray.notify(text[:250] or " ", title[:60])
            except Exception as e:  # noqa: BLE001
                log(f"notify: {e}")
        self._icon()

    # ------------------------------------------------------------ the tray
    def _image(self, bad=False):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((2, 2, 62, 62), 14, fill=(11, 50, 71, 255))
        d.line([(10, 36), (22, 36), (28, 18), (36, 48), (42, 30), (54, 30)], fill=(255, 141, 123, 255) if bad else (127, 214, 245, 255),
               width=6, joint="curve")
        return img

    def _icon(self):
        bad = sum(1 for p in self.core.node_problems.values() if p)
        if self.tray:
            try:
                self.tray.icon = self._image(bool(bad))
                self.tray.title = f"{NAME}: " + (f"{bad} node{'' if bad == 1 else 's'} with a problem" if bad else "all good" if self.cfg["nodes"] else "no nodes yet")
            except Exception as e:  # noqa: BLE001
                log(f"tray: {e}")

    def start_tray(self):
        if not pystray:
            return
        item = pystray.MenuItem
        menu = pystray.Menu(
            item(f"Open {NAME}", lambda *_: self.show(), default=True),
            item("Slot countdown", lambda *_: self.core.call("alerts", json.dumps({"countdown": not self.cfg.get("countdown")})),
                 checked=lambda _i: bool(self.cfg.get("countdown"))),
            item("Check the nodes now", lambda *_: threading.Thread(target=self.core.background_check, daemon=True).start()),
            pystray.Menu.SEPARATOR,
            item("Exit", lambda *_: threading.Thread(target=self.quit, daemon=True).start()))

        class Icon(pystray.Icon):
            def _on_notify(self, wparam, lparam):       # WM_CONTEXTMENU: the keyboard's menu key, and some Windows 11 shells
                return super()._on_notify(wparam, 0x0205 if lparam == 0x007B else lparam)
        try:
            self.tray = (Icon if WINDOWS else pystray.Icon)("IceRootNodeTool", self._image(), NAME, menu)
            self.tray.run_detached()
        except Exception as e:  # noqa: BLE001
            self.tray = None
            log(f"tray: {e}")

    # ------------------------------------------------------------ the windows
    def run(self, hidden=False):
        """Open the window and stay until it is closed for good."""
        import webview
        self.webview = webview
        webview.settings["ALLOW_DOWNLOADS"] = True          # the page's own files: settings, keys, the setup report
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        port = os.environ.get("SLOTWATCH_DEBUG_PORT")       # for the test on GitHub
        if port:
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(port)
        size = self.cfg.get("window") or {}
        w, h = (max(lo, min(4000, int(size.get(k) or d))) for k, lo, d in (("w", 420, 1180), ("h", 560, 820)))
        place = {k: int(size[k]) for k in ("x", "y") if isinstance(size.get(k), (int, float))} if self._on_screen(webview, size) else {}
        w, h, middle = self._fit(webview, w, h)
        place = place or middle
        hidden = hidden and bool(self.tray)
        color = COLORS["light" if self.cfg["theme"] == "light" else "dark"]
        self.window = webview.create_window(NAME, self.server.url(), width=w, height=h, min_size=(420, 560), hidden=hidden, background_color=color,
                                            text_select=True, **place)
        ev = self.window.events
        ev.closing += self._closing
        ev.minimized += lambda *_: self.core.set_visible(False)
        ev.restored += lambda *_: self.core.set_visible(True)
        ev.shown += lambda *_: self.core.set_visible(not hidden)
        webview.start(self._mini, private_mode=False, storage_path=str(ops.app_dir() / "webview"))

    @staticmethod
    def _fit(webview, w, h):
        """(width, height, place): in the middle, and no larger than the screen has room for with its taskbar."""
        try:
            import ctypes
            scale, s = ctypes.windll.user32.GetDpiForSystem() / 96, webview.screens[0]
            sw, sh = int(s.width / scale), int(s.height / scale)
            w, h = max(420, min(w, sw - 24)), max(560, min(h, sh - 72))
            return w, h, {"x": int(s.x / scale) + (sw - w) // 2, "y": int(s.y / scale) + max(0, sh - 48 - h) // 2}
        except Exception:  # noqa: BLE001
            return w, h, {}

    @staticmethod
    def _on_screen(webview, size):
        """Whether the title bar of the saved place is still on one of the screens."""
        try:
            x, y = size["x"] + 100, size["y"] + 10
            return any(s.x <= x < s.x + s.width and s.y <= y < s.y + s.height for s in webview.screens)
        except Exception:  # noqa: BLE001
            return False

    def _remember(self):
        w = self.window
        try:
            if w.width > 300 and w.x > -30000:      # not while it is minimized
                self.cfg["window"] = {"w": w.width, "h": w.height, "x": w.x, "y": w.y}
                ops.save_config(self.cfg)
        except Exception as e:  # noqa: BLE001
            log(f"window: {e}")

    def show(self):
        if self.window:
            self.window.show()
            self.window.restore()
            self.core.set_visible(True)
        else:
            self.browse()

    def _closing(self):
        """False keeps the app running."""
        if self.quitting:
            return True
        threading.Thread(target=self._close, daemon=True).start()
        return False

    def _close(self):
        if not (self.tray and self.alerts() and self.cfg["alerts"].get("tray", True)):
            return self.quit()
        self._remember()
        self.window.hide()
        self.core.set_visible(False)
        if not self.told:
            self.told = True
            self.notify(NAME, "Still watching your nodes. Right-click the icon here to exit.")

    def quit(self, sure=False):
        """End the app. Asks when that would stop something."""
        c = self.core
        what = "A node is being set up" if c.setup_running else c.busy and f"{c.busy} is still running" or c.pending and f"{c.pending['label']} waits for a safe moment"
        if what and not sure:
            if self.asking:
                return
            self.show()
            self.asking = True
            try:
                if not c._ask("Close Slotwatch?", f"{what}. Closing ends that." + (" You can go on with the setup later: every step is safe to repeat."
                                                                                  if c.setup_running else ""), "Close"):
                    return
            finally:
                self.asking = False
        self.quitting = True
        if self.window:
            self._remember()
        for w in (self.small, self.window):
            if w:
                w.destroy()
        self.end()

    def end(self):
        if self.core.setup_stop:
            self.core.setup_stop.set()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:  # noqa: BLE001
                pass
        os._exit(0)         # threads that wait for a server must not hold the app

    def _mini(self):
        """The small window of the slot countdown: there while the setting is on."""
        if not (self.webview and self.window) or self.quitting:
            return
        on = bool(self.cfg.get("countdown"))
        if on and not self.small:
            pos = self.cfg.get("mini_pos")
            place = {"x": int(pos[0]), "y": int(pos[1])} if isinstance(pos, list) and len(pos) == 2 and \
                self._on_screen(self.webview, {"x": pos[0] - 60, "y": pos[1]}) else {}
            self.small = m = self.webview.create_window("Your slot", self.server.url("mini.html"), width=340, height=190, resizable=False, on_top=True,
                                                        background_color=COLORS["light" if self.cfg["theme"] == "light" else "dark"], **place)
            m.events.closing += self._mini_closing
            m.events.shown += lambda *_: title_bar(m, self.dark)
        elif not on and self.small:
            m, self.small = self.small, None
            m.destroy()

    def _mini_closing(self):
        m, self.small = self.small, None
        if m and not self.quitting:
            self.cfg["mini_pos"] = [m.x, m.y]
            self.cfg["countdown"] = False
            ops.save_config(self.cfg)
            self.core._sync_watch()

    # ------------------------------------------------------------ without WebView2: a browser shows the same pages
    def browse(self):
        edge = ops.edge_path()
        if edge:
            subprocess.Popen([edge, f"--app={self.server.url()}", "--window-size=1180,820", "--no-first-run"])
        else:
            webbrowser.open(self.server.url())

    def run_browser(self, open_it=True):
        if open_it:
            self.browse()
        self.core.set_visible(True)
        while True:
            time.sleep(5)
            seen = time.time() - self.server.heard < GONE
            self.core.set_visible(seen)
            if not seen and open_it and not (self.tray and self.alerts()) and not (self.core.busy or self.core.setup_running or self.core.pending):
                self.end()


def selftest():
    """Used by the release build: exit 0 when the packaged program has everything it needs."""
    import core
    import node_ssh as ssh
    import node_sync as sync
    from node_payout_setup import files
    problems = [f"missing {f}" for f in ("heartwood-health.sh", "icon.ico", "CHANGELOG.md", "ui/index.html", "ui/app.js", "ui/mini.html", "ui/fonts/Saira-Regular.ttf",
                                         "ui/xterm/xterm.js") if not (ops.HERE / f).exists()]

    def check(name, fn):
        try:
            assert fn()
        except Exception as e:  # noqa: BLE001
            problems.append(f"{name}: {e!r}")
    check("core", lambda: core.Core)
    check("live page", lambda: b"frame.css" in web.live_page() and (web.dashboard() / "app.js").exists())
    check("voter rewards", lambda: all(files().values()))
    check("crypto", lambda: sync.unpack(sync.pack({"a": 1}, "selftest password"), "selftest password") == {"a": 1} and ssh.Ed25519PrivateKey.generate().public_key())
    if WINDOWS:
        check("pystray and pillow", lambda: pystray)
        check("dpapi", lambda: draft.unseal(draft.seal({"pw1": "selftest ž"})) == {"pw1": "selftest ž"})

        def window():
            import webview.platforms.edgechromium as e      # loads .NET and the WebView2 files of the package
            return e.WebView2
        check("window", window)
    (ops.app_dir() / "selftest.txt").write_text("\n".join(problems) or "ok", encoding="utf-8")
    sys.exit(1 if problems else 0)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tray", action="store_true", help="start without the window")
    p.add_argument("--updated", action="store_true", help="started by the installer")
    p.add_argument("--selftest", action="store_true")
    p.add_argument("--serve", metavar="PORT", type=int, help="only hand out the pages and print their address")
    a, _ = p.parse_known_args()
    if a.selftest:
        selftest()
    single = Single() if WINDOWS and not a.serve else None
    if single and not single.first:
        single.call_first()
        return
    app = App(a.serve or web.PORT)
    if app.cfg["alerts"].get("autostart") and startup_file().exists():
        set_autostart(True)         # the program may have moved
    if a.serve:
        print(app.server.url(), flush=True)
        app.run_browser(False)
    app.start_tray()
    if single:
        single.wait(app.show)
    if has_webview():
        try:
            app.run(a.tray)
            app.end()
        except Exception as e:  # noqa: BLE001 - the pages can still be shown
            log(f"window: {e!r}")
            app.window = None
    app.run_browser(not (a.tray and app.tray) or not app.tray)


if __name__ == "__main__":
    main()
