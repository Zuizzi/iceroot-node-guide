"""IceRoot Node Tool - colours and font, shared by every screen. The dark theme is Slotwatch's (dashboard/).

Within one theme every value is different, even if only by one step: switching themes recolours widgets by
looking up which name a colour has.
"""
import node_ops as ops

THEMES = {
    "dark": {
        "bg": "#062536", "panel": "#0b3247", "ink": "#eaf6fa", "mute": "#9dbccb", "rule": "#1f4c63",
        "border": "#47748b", "accent": "#ffb633", "accent_h": "#ffc65c", "onaccent": "#062537",
        "hover": "#123f56", "press": "#1b4d66", "dis_bg": "#0a2c3f", "dis_fg": "#5f8799",
        "brick": "#ff7a66", "danger_h": "#3a2c36", "ok": "#dff3fa", "warn": "#ffb634", "field": "#062535",
        "faint": "#47748c", "grid": "#164055", "strip": "#123f57", "net": "#3b9cc7", "link": "#eaf6fb",
        "made": "#3b9cc6", "final": "#dff3fb", "slot": "#ffb635", "miss": "#ff7a67", "todo": "#47748a",
        "ring": "#123f58",
        "term": "#041b28", "termink": "#d9ebf2", "t_ok": "#7fd0ee", "t_bad": "#ff9484", "t_warn": "#ffc766",
        "t_me": "#eaf6fc", "t_dim": "#86a8b8"},
    "light": {
        "bg": "#e8f3f7", "panel": "#fbfeff", "ink": "#062536", "mute": "#456474", "rule": "#c3dae4",
        "border": "#8fb0bf", "accent": "#0b5f86", "accent_h": "#094e6f", "onaccent": "#ffffff",
        "hover": "#dcedf4", "press": "#c9e1eb", "dis_bg": "#e3eef3", "dis_fg": "#8ba6b3",
        "brick": "#b93620", "danger_h": "#fbe6e1", "ok": "#0b5f87", "warn": "#8f5600", "field": "#fbfefe",
        "faint": "#8fb0be", "grid": "#d7e7ee", "strip": "#d3e6ee", "net": "#3b8fb6", "link": "#0b5f88",
        "made": "#3b8fb7", "final": "#0b4966", "slot": "#e08a00", "miss": "#c9412a", "todo": "#8fb0bd",
        "ring": "#cfe3ec",
        "term": "#062537", "termink": "#d9ebf2", "t_ok": "#7fd0ee", "t_bad": "#ff9484", "t_warn": "#ffc766",
        "t_me": "#eaf6fc", "t_dim": "#86a8b8"},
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


def load_fonts():
    """Make the bundled Saira font available to this process only (nothing is installed). True when it worked."""
    if not ops.is_windows():
        return False
    try:
        import ctypes
        add = ctypes.windll.gdi32.AddFontResourceExW
        files = [ops.HERE / "fonts" / f"Saira-{s}.ttf" for s in ("Regular", "Bold")]
        return all([add(str(f), 0x10, 0) for f in files])  # 0x10 = FR_PRIVATE; a list, so that both are tried
    except Exception:  # noqa: BLE001  the tool works with Segoe UI too
        return False


FONT = ("Saira" if load_fonts() else "Segoe UI" if ops.is_windows() else "DejaVu Sans", 10)
MONO = ("Consolas", 10) if ops.is_windows() else ("DejaVu Sans Mono", 9)
