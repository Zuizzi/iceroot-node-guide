"""IceRoot Node Tool - switch between views without showing how the new one is painted (Windows only).

Windows paints every widget by itself, and the screen shows that work half done. So a picture of the old view lies
over the window for the moment in which the new one is painted underneath. Where taking the picture is slow (remote
desktop, no graphics card) the views change without it.
"""
import time

import node_ops as ops

SS_BITMAP, WS_POPUP = 0x0E, 0x80000000
EX_STYLE = 0x80 | 0x20 | 0x08000000 | 0x80000    # tool window, click-through, never active, layered
SLOW = .06                                       # seconds; two pictures in a row that take longer are the last ones
SHOW = 0x10 | 0x40                               # SetWindowPos: do not activate, show


class Curtain:
    """up() and down() around a change. Whatever fails, the window itself is never touched."""

    def __init__(self, root):
        self.root, self.hwnd, self.slow = root, None, 0
        if not ops.is_windows():
            return
        import ctypes
        from ctypes import wintypes as w
        self.user = u = ctypes.WinDLL("user32")
        self.gdi = g = ctypes.WinDLL("gdi32")
        self.dwm = ctypes.WinDLL("dwmapi")
        for lib, name, res, args in (
                (u, "CreateWindowExW", w.HWND, (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND,
                                                w.HMENU, w.HINSTANCE, w.LPVOID)),
                (u, "GetAncestor", w.HWND, (w.HWND, w.UINT)),
                (u, "SetLayeredWindowAttributes", w.BOOL, (w.HWND, w.DWORD, w.BYTE, w.DWORD)),
                (u, "SetWindowPos", w.BOOL, (w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT)),
                (u, "ShowWindow", w.BOOL, (w.HWND, ctypes.c_int)),
                (u, "UpdateWindow", w.BOOL, (w.HWND,)),
                (u, "SendMessageW", ctypes.c_ssize_t, (w.HWND, w.UINT, w.WPARAM, w.LPARAM)),
                (u, "GetDC", w.HDC, (w.HWND,)),
                (u, "ReleaseDC", ctypes.c_int, (w.HWND, w.HDC)),
                (g, "CreateCompatibleDC", w.HDC, (w.HDC,)),
                (g, "CreateCompatibleBitmap", w.HBITMAP, (w.HDC, ctypes.c_int, ctypes.c_int)),
                (g, "SelectObject", w.HGDIOBJ, (w.HDC, w.HGDIOBJ)),
                (g, "BitBlt", w.BOOL, (w.HDC, *[ctypes.c_int] * 4, w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD)),
                (g, "DeleteDC", w.BOOL, (w.HDC,)),
                (g, "DeleteObject", w.BOOL, (w.HGDIOBJ,))):
            f = getattr(lib, name)
            f.restype, f.argtypes = res, args

    def up(self):
        """Put the picture over the window. False when that is not possible: change without it then."""
        r = self.root
        if not ops.is_windows() or self.slow >= 2 or r.state() not in ("normal", "zoomed") or not r.winfo_viewable():
            return False
        start = time.monotonic()
        try:
            u, g = self.user, self.gdi
            if not self.hwnd:
                self.hwnd = u.CreateWindowExW(EX_STYLE, "Static", None, WS_POPUP | SS_BITMAP, 0, 0, 1, 1,
                                              u.GetAncestor(r.winfo_id(), 2), None, None, None)
                if not self.hwnd:
                    return False
            x, y, w, h = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()
            screen = u.GetDC(None)
            mem = g.CreateCompatibleDC(screen)
            pic = g.CreateCompatibleBitmap(screen, w, h)
            old = g.SelectObject(mem, pic)
            ok = g.BitBlt(mem, 0, 0, w, h, screen, x, y, 0x00CC0020)    # SRCCOPY
            g.SelectObject(mem, old)
            g.DeleteDC(mem)
            u.ReleaseDC(None, screen)
            if not ok:       # locked screen
                g.DeleteObject(pic)
                return False
            self._picture(pic)
            u.SetLayeredWindowAttributes(self.hwnd, 0, 0, 2)
            u.SetWindowPos(self.hwnd, None, x, y, w, h, SHOW)
            u.UpdateWindow(self.hwnd)
            u.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)
            self.dwm.DwmFlush()    # from the next frame on the picture is on the screen
            self.took = time.monotonic() - start
            self.slow = self.slow + 1 if self.took > SLOW else 0
            return True
        except Exception:  # noqa: BLE001
            self.down()
            return False

    def down(self):
        if self.hwnd:
            self.dwm.DwmFlush()    # what was painted so far is in the window by then
            self.user.ShowWindow(self.hwnd, 0)
            self._picture(None)

    def _picture(self, pic):
        old = self.user.SendMessageW(self.hwnd, 0x172, 0, pic or 0)    # STM_SETIMAGE
        if old:
            self.gdi.DeleteObject(old)
