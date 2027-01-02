"""Slotwatch - updating the app itself from its GitHub releases (no GUI code here)."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = "Zuizzi/slotwatch"      # after a rename GitHub sends requests for the old name on to the new one
SETUP = "IceRoot-Node-Tool-Setup.exe"
APK = "IceRoot-Node-Tool.apk"       # the Android app
SUMS = "SHA256SUMS.txt"
UA = {"User-Agent": "IceRootNodeTool"}


def site(url=""):
    """Address of the web pages. GitHub does not forward those after a rename, so the repository's name is taken from
    url, the address of a release, which always has the current one."""
    m = re.match(r"https://github\.com/([\w-]+)/([\w.-]+)/releases/", url)
    owner, name = m.groups() if m else REPO.split("/")
    return f"https://{owner.lower()}.github.io/{name}/"


def install_type():
    """'installed' (Setup.exe), 'portable' (zip with the .exe) or 'python' (source with the .bat)."""
    if not getattr(sys, "frozen", False):
        return "python"
    return "installed" if (Path(sys.executable).parent / "unins000.exe").exists() else "portable"


def _ver(v):
    parts = [int(x) for x in v.lstrip("v").split(".") if x.isdigit()]
    return tuple(parts + [0] * (3 - len(parts)))


def is_newer(latest, current):
    try:
        return _ver(latest) > _ver(current)
    except ValueError:
        return False


def latest(opener=urllib.request.urlopen):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest", headers=UA)
    with opener(req, timeout=15) as r:
        rel = json.loads(r.read().decode())
    return {"tag": rel.get("tag_name", ""), "version": rel.get("tag_name", "").lstrip("v"),
            "url": rel.get("html_url", ""),
            "assets": {a["name"]: a["browser_download_url"] for a in rel.get("assets", [])}}


def download(url, dest, progress=None, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers=UA)
    with opener(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    return dest


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sums(text):
    out = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and len(parts[0]) == 64:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def fetch_installer(rel, progress=None, opener=urllib.request.urlopen, name=SETUP):
    """Download name (Setup.exe) of a release to a temp folder and verify it against the release's SHA256SUMS.txt."""
    a = rel["assets"]
    if name not in a or SUMS not in a:
        raise RuntimeError("This release has no installer checksum; download it from the web page instead.")
    d = Path(tempfile.mkdtemp(prefix="iceroot-update-"))
    sums_path = download(a[SUMS], d / SUMS, opener=opener)
    want = parse_sums(sums_path.read_text("utf-8", "replace")).get(name)
    if not want:
        raise RuntimeError("The checksum file does not list the installer.")
    setup = download(a[name], d / name.replace(".", f"-{rel['version']}.", 1), progress, opener)
    got = sha256(setup)
    if got != want:
        setup.unlink(missing_ok=True)
        raise RuntimeError(f"Checksum mismatch (expected {want[:12]}..., got {got[:12]}...). Update stopped.")
    return setup


def run_installer(setup):
    """Start the installer silently and detached; it replaces the program and starts the new version."""
    log = Path(setup).with_suffix(".log")
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      f"/LOG={log}"], creationflags=flags, close_fds=True)
