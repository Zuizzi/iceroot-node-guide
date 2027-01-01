"""IceRoot Node Tool - settings in one encrypted file, to move them between the Windows tool and the Android app.

The file holds the saved nodes, the SSH keys that open them, the trusted server keys, the validator page and the alert
rules. It is always encrypted: AES-256-GCM with a key made from the password by scrypt. Without the password it cannot
be read, and a changed file is refused.

Importing adds and updates; it never removes a node and never replaces an SSH key or a trusted server key that is
already here. What belongs to one device stays there: alerts on or off, tray, start with Windows, theme.
"""
import base64
import hashlib
import json
import os
import re
import time
from pathlib import Path

import node_net as net
import node_ops as ops
import node_ssh as ssh
import node_watch as watch

FORMAT, VERSION = "iceroot-node-tool-settings", 1
MIN_PASSWORD = 10
SCRYPT_N = 2 ** 16          # with r = 8: 64 MB and well under a second on a PC
MAX_FILE = 2_000_000
ALERT_RULES = ("interval", "behind", "disk", "release", "disk_pct", "validator", "auto_drop")
HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,252}")
USER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9._-]{0,63}")
ADDR_RE = re.compile(r"[a-z0-9]{0,140}")
KEY_TYPE_RE = re.compile(r"[a-z0-9@.-]{3,60}")


class SyncError(Exception):
    """Its text is shown to the user."""


def file_name():
    return time.strftime("iceroot-settings-%Y-%m-%d.iceroot")


# ---------------------------------------------------------------- the encrypted file

def _head(n, salt, nonce):
    return f"{FORMAT}|{VERSION}|scrypt|{n}|8|1|{salt}|{nonce}".encode()


def _key(password, salt, n):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=8, p=1, maxmem=n * 8 * 128 * 2, dklen=32)


def pack(payload, password):
    if len(password) < MIN_PASSWORD:
        raise SyncError(f"The password needs at least {MIN_PASSWORD} characters. The file opens your servers.")
    salt, nonce = os.urandom(16), os.urandom(12)
    s, n = base64.b64encode(salt).decode(), base64.b64encode(nonce).decode()
    data = ssh.aes_gcm(True, _key(password, salt, SCRYPT_N), nonce, json.dumps(payload).encode(), _head(SCRYPT_N, s, n))
    return json.dumps({"format": FORMAT, "version": VERSION, "kdf": "scrypt", "n": SCRYPT_N, "salt": s, "nonce": n,
                       "data": base64.b64encode(data).decode()}, indent=1).encode()


def unpack(blob, password):
    try:
        d = json.loads(blob.decode("utf-8")) if len(blob) <= MAX_FILE else {}
        if d.get("format") != FORMAT:
            raise ValueError
    except (ValueError, AttributeError):
        raise SyncError("This is not a settings file of the IceRoot Node Tool.") from None
    if d.get("version") != VERSION:
        raise SyncError("This file was made by a newer version of the tool. Update this app first.")
    try:
        n, salt, nonce = int(d["n"]), base64.b64decode(d["salt"]), base64.b64decode(d["nonce"])
        data = base64.b64decode(d["data"])
        if not (2 ** 14 <= n <= 2 ** 18 and n & (n - 1) == 0 and len(salt) == 16 and len(nonce) == 12):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        raise SyncError("The file is damaged.") from None
    try:
        return json.loads(ssh.aes_gcm(False, _key(password, salt, n), nonce, data, _head(n, d["salt"], d["nonce"])))
    except ValueError:
        raise SyncError("Wrong password, or the file was changed.") from None


# ---------------------------------------------------------------- export

def _host_id(host, port):
    return host if int(port) == 22 else f"[{host}]:{port}"


def _known():
    """[(server, kind of key, key)] this device trusts."""
    rows = (ln.split() for ln in ops.known_hosts_path().read_text("utf-8").splitlines() if not ln.startswith("#"))
    return [tuple(r[:3]) for r in rows if len(r) >= 3]


def collect(cfg, made_by, with_keys=True):
    """The settings of this device as plain data."""
    keys, nodes, main = {}, [], None

    def key_id(path):
        """Name of a key file in the export, or None when the key is not exported."""
        try:
            text = Path(path).read_text("utf-8") if with_keys and path else None
            pub = ssh.public_of(text) if text else None
        except (OSError, ValueError, RuntimeError):
            return None
        if not pub:
            return None
        kid = hashlib.sha256(pub.encode()).hexdigest()[:16]
        keys[kid] = text
        return kid
    for n in cfg.get("nodes", []):
        nodes.append({**{k: n[k] for k in ("host", "port", "user", "watch", "role", "relay", "address", "link", "network") if k in n},
                      "name": watch.node_name(n), "key": key_id(n.get("key") or cfg.get("key"))})
    main = key_id(cfg.get("key"))
    hosts = {_host_id(n["host"], n["port"]) for n in nodes}
    al = cfg.get("alerts", {})
    return {"made": int(time.time()), "by": made_by, "nodes": nodes, "keys": keys, "main_key": main,
            "known_hosts": [list(r) for r in _known() if r[0] in hosts], "validator": cfg.get("validator") or {},
            "alerts": {k: al[k] for k in ALERT_RULES if k in al}, "backup_db": bool(cfg.get("backup_db"))}


# ---------------------------------------------------------------- import

def _text(v, limit=200):
    return v.strip()[:limit] if isinstance(v, str) and "\n" not in v and "\r" not in v else ""


def _clean(p):
    """Only what has the expected form: the values end up in commands and file names."""
    try:
        nodes = []
        for n in p["nodes"]:
            host, port, user = n["host"], int(n["port"]), n["user"]
            if not (HOST_RE.fullmatch(host) and 0 < port < 65536 and USER_RE.fullmatch(user)):
                raise ValueError
            c = {"host": host, "port": port, "user": user, "watch": bool(n.get("watch")),
                 "role": "forger" if n.get("role") == "forger" else "relay", "name": _text(n.get("name"), 80),
                 "key": n.get("key") if n.get("key") in p["keys"] else None}
            if n.get("network"):
                c["network"] = net.need(n["network"]).key
            if c["role"] == "forger":
                c.update(relay=_text(n.get("relay"), 80), link="public" if n.get("link") == "public" else "wireguard")
            if n.get("address") and ADDR_RE.fullmatch(n["address"]):
                c["address"] = n["address"]
            nodes.append(c)
        keys = {k: (t, ssh.public_of(t)) for k, t in p["keys"].items() if re.fullmatch(r"[0-9a-f]{16}", k)}
        known = [(h, t, b) for h, t, b in p.get("known_hosts", [])
                 if re.fullmatch(r"[A-Za-z0-9\[\].:_-]+", h) and KEY_TYPE_RE.fullmatch(t) and base64.b64decode(b, validate=True)]
        va, al = p.get("validator") or {}, p.get("alerts") or {}
        validator = {k: _text(va.get(k)) for k in ("address", "name", "p2p", "node", "node_id") if _text(va.get(k))}
        more = [a for a in va.get("more") or [] if isinstance(a, str) and a and ADDR_RE.fullmatch(a)][:50]
        if more:        # tracked validators of the Android app
            validator["more"] = more
        validator["checks"] = {k: True for k, v in (va.get("checks") or {}).items() if v is True and len(k) < 40}
        alerts = {k: bool(al[k]) for k in ("behind", "disk", "release", "validator", "auto_drop") if k in al}
        for k, low, high in (("interval", 2, 60), ("disk_pct", 50, 99)):
            if k in al:
                alerts[k] = min(high, max(low, int(al[k])))
        return {"nodes": nodes, "keys": keys, "main_key": p.get("main_key"), "known_hosts": known, "validator": validator,
                "alerts": alerts, "backup_db": bool(p.get("backup_db")), "by": _text(p.get("by"), 60),
                "made": int(p.get("made") or 0)}
    except net.Closed as e:
        raise SyncError(str(e)) from None
    except (KeyError, ValueError, TypeError, AttributeError, RuntimeError):
        raise SyncError("The file is damaged.") from None


def read(blob, password):
    """Open an exported file. Raises SyncError."""
    return _clean(unpack(blob, password))


def _where(n):
    return n["host"], int(n["port"]), n["user"]


def preview(cfg, p):
    """Text for the question before the import."""
    here = {_where(n) for n in cfg["nodes"]}
    new = [n for n in p["nodes"] if _where(n) not in here]
    lines = [f"Made {time.strftime('%d.%m.%Y %H:%M', time.localtime(p['made']))} by {p['by'] or 'the tool'}.", ""]
    lines += [f"New {n['role']}: {n['name'] or n['host']}" for n in new]
    old = len(p["nodes"]) - len(new)
    if old:
        lines.append(f"Already here and updated: {old} node{'s' if old > 1 else ''}")
    if not p["nodes"]:
        lines.append("The file has no nodes.")
    lines.append("SSH keys are included: no new login is needed." if p["keys"] else
                 "No SSH keys in the file: use Set up key login on each new node.")
    lines += ["Also: the validator page and the alert rules.", "", "Nothing here is removed, and nothing changes on your servers."]
    return "\n".join(lines)


def _store_key(cfg, text, pub, main):
    """Path of an imported key here. A key file that exists is never replaced."""
    default = Path(cfg.get("key") or ops.default_key_path())
    if default.exists():
        try:
            if ssh.public_of(default.read_text("utf-8")) == pub:
                return str(default)
        except (OSError, ValueError, RuntimeError):
            pass
    folder = ops.app_dir() / "keys"
    path = default if main and not default.exists() else folder / hashlib.sha256(pub.encode()).hexdigest()[:16]
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        path.with_name(path.name + ".pub").write_text(pub + " iceroot-node-tool\n", encoding="utf-8")
    return str(path)


def apply(cfg, p):
    """Merge p (from read) into cfg. Returns lines that say what was done. The caller saves cfg."""
    said = []
    paths = {k: _store_key(cfg, text, pub, k == p["main_key"]) for k, (text, pub) in p["keys"].items()}
    names, added, updated = {}, 0, 0
    taken = {watch.node_name(n) for n in cfg["nodes"]}
    for n in p["nodes"]:
        old = next((x for x in cfg["nodes"] if _where(x) == _where(n)), None)
        fields = {k: n[k] for k in ("role", "relay", "link", "address", "watch", "network") if k in n}
        if old:
            old.update(fields)
            if not (old.get("key") and Path(old["key"]).exists()) and n["key"]:
                old["key"] = paths[n["key"]]
            names[n["name"]] = watch.node_name(old)
            updated += 1
            continue
        want = name = n["name"] or f"{n['user']}@{n['host']}"
        i = 2
        while name in taken:
            name, i = f"{want} ({i})", i + 1
        taken.add(name)
        names[n["name"]] = name
        cfg["nodes"].append({"host": n["host"], "port": n["port"], "user": n["user"], "name": name,
                             "key": paths.get(n["key"]) or cfg["key"], **fields})
        added += 1
    for n in cfg["nodes"]:   # a forger names its relay
        if any(_where(n) == _where(x) for x in p["nodes"]) and n.get("relay") in names:
            n["relay"] = names[n["relay"]]
    said.append(f"{added} node{'' if added == 1 else 's'} added, {updated} updated.")
    have = _known()
    hosts = {h for h, _t, _b in have}
    fresh = [r for r in p["known_hosts"] if r[0] not in hosts]
    if fresh:
        path = ops.known_hosts_path()
        text = path.read_text("utf-8")
        path.write_text(text + ("\n" if text and not text.endswith("\n") else "")
                        + "".join(" ".join(r) + "\n" for r in fresh), encoding="utf-8")
    other = sorted({r[0] for r in p["known_hosts"] if r[0] in hosts and r not in have
                    and any(h == r[0] and t == r[1] for h, t, _b in have)})
    if other:
        said.append("Another server key is trusted here for " + ", ".join(other) + ". It was kept; check it if a "
                    "connection is refused.")
    va = cfg.setdefault("validator", {})
    checks = {**(va.get("checks") or {}), **p["validator"]["checks"]}
    more = list(dict.fromkeys([*(va.get("more") or []), *(p["validator"].get("more") or [])]))
    va.update({k: v for k, v in p["validator"].items() if k != "checks"}, checks=checks, **({"more": more} if more else {}))
    if va.get("node") in names:
        va["node"] = names[va["node"]]
    cfg.setdefault("alerts", {}).update(p["alerts"])
    cfg["backup_db"] = p["backup_db"]
    return said
