"""IceRoot node tool - the SSH connection in the Android app, on top of Ssh.kt.

Same names and behaviour as tool/node_ssh.py, which uses paramiko. Keep the two alike.
"""
import base64
import hashlib
import os
import time
from pathlib import Path

from java import jarray, jbyte, jclass
from java.lang import String
from java.security import GeneralSecurityException
from javax.crypto import Cipher
from javax.crypto.spec import GCMParameterSpec, SecretKeySpec

import node_ops as ops    # node_ops imports this module; it is used only inside the functions


Ssh = jclass("io.github.zuizzi.nodetool.Ssh")    # not "from io.github...": io is a Python module


def _j(data: bytes):
    return jarray(jbyte)(data)


# ---------------------------------------------------------------- keys

def ensure_key(path) -> tuple:
    """Create an Ed25519 key pair if missing. Returns (path, public_key_line, created)."""
    path = Path(path)
    pub = path.with_name(path.name + ".pub")
    created = False
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        priv, line = Ssh.newKey()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(str(priv))
        pub.write_text(str(line) + " iceroot-node-tool@android\n")
        created = True
    if not pub.exists():
        pub.write_text(public_of(path.read_text()) + " iceroot-node-tool\n")
    return path, pub.read_text().strip(), created


def public_of(text) -> str:
    """'type base64' of the public part of an unencrypted private key. Raises ValueError when it is none."""
    try:
        return str(Ssh.publicOf(_j(text.encode())))
    except Exception as e:  # noqa: BLE001 - many kinds, one meaning
        raise ValueError("not a private key") from e


class Key:
    """A server's public key."""

    def __init__(self, kind, b64):
        self.kind, self.b64 = kind, b64

    def get_name(self):
        return self.kind

    def asbytes(self):
        return base64.b64decode(self.b64)


def fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


# ---------------------------------------------------------------- connection

class UnknownHost(Exception):
    def __init__(self, hostname, key):
        self.hostname, self.key = hostname, key
        super().__init__(f"Unknown server {hostname} ({key.get_name()} {fingerprint(key)})")


def trust_host(hostname: str, key):
    with ops.known_hosts_path().open("a", encoding="utf-8") as f:
        f.write(f"{hostname} {key.kind} {key.b64}\n")


class Node:
    def __init__(self, host, port, user, key_path):
        self.host, self.port, self.user, self.key_path = host, int(port), user, str(key_path)
        self.client = None

    def _name(self):
        return self.host if self.port == 22 else f"[{self.host}]:{self.port}"

    def connect(self, password=None, timeout=15):
        key = None
        if password is None:
            try:
                key = _j(Path(self.key_path).read_bytes())
            except FileNotFoundError:
                raise RuntimeError(f"No such file: {self.key_path}") from None
        rows = [ln.split() for ln in ops.known_hosts_path().read_text("utf-8").splitlines()]
        known = [f"{r[1]} {r[2]}" for r in rows if len(r) >= 3 and r[0] == self._name()]
        c = Ssh.connect(self.host, self.port, self.user, key, password, jarray(String)(known), int(timeout * 1000))
        if c.failure is not None:
            kind, _, text = str(c.failure).partition("|")
            if kind == "unknown":
                raise UnknownHost(self._name(), Key(*text.split("|")))
            if kind == "changed":
                raise RuntimeError(f"The key of the server {self._name()} is not the one you trusted before. Either the "
                                   "server was installed again, or this is not your server. Not connected.")
            raise RuntimeError(text)
        self.close()
        self.client = c
        return self

    def alive(self):
        return bool(self.client and self.client.getAlive())

    def close(self):
        if self.client:
            self.client.close()
        self.client = None

    def run(self, script, on_line=None, stop=None, timeout=None, env_pre=True):
        """Run a bash script remotely. Streams lines to on_line. Returns (exit_code, output).

        timeout: seconds without any output after which the connection counts as dead."""
        if not self.alive():
            self.connect()
        r = self.client.run(_j((ops.EXTRA_PRE + (ops.PRE if env_pre else "") + "\n" + script + "\n").encode()))
        buf, out = b"", []
        heard = time.monotonic()
        while not r.getDone():
            if timeout and time.monotonic() - heard > timeout:
                r.close()
                raise TimeoutError(f"{self.host} does not answer")
            if stop is not None and stop.is_set():
                r.close()
                return -1, "\n".join(out)
            got = bytes(r.read(200))
            if not got:
                continue
            heard = time.monotonic()
            *lines, buf = (buf + got).split(b"\n")
            for ln in lines:
                s = ln.decode("utf-8", "replace").rstrip("\r")
                out.append(s)
                if on_line:
                    on_line(s)
        if buf:
            out.append(buf.decode("utf-8", "replace"))
            if on_line:
                on_line(out[-1])
        code = r.getExit()
        r.close()
        return code, "\n".join(out)

    def get(self, remote, local):
        Path(local).write_bytes(bytes(self.client.get(remote)))

    def put_file(self, local, remote, mode=0o600):
        """Copy a local file to the server."""
        self.put_bytes(remote, Path(local).read_bytes(), mode)

    def put_bytes(self, remote, data, mode=0o600):
        """Write a file on the server; it is created private before any byte is written."""
        self.client.put(_j(data), remote, mode)

    def put_text(self, remote, text, mode=0o755):
        self.client.put(_j(text.encode()), remote, mode)

    def shell(self, cols, rows):
        return Shell(self.client.shell(cols, rows))


class Shell:
    """An interactive terminal on the server."""

    def __init__(self, sh):
        self.sh = sh

    def read(self, ms):
        """What the server sent, after at most ms; None when the terminal has ended."""
        return None if self.sh.getDone() else bytes(self.sh.read(ms))

    def write(self, data: bytes):
        self.sh.write(_j(data))

    def resize(self, cols, rows):
        self.sh.resize(cols, rows)

    def close(self):
        self.sh.close()


# ---------------------------------------------------------------- settings file

def aes_gcm(encrypt, key, nonce, data, extra):
    """AES-256-GCM. Raises ValueError when the data was changed or the key is wrong."""
    c = Cipher.getInstance("AES/GCM/NoPadding")
    c.init(Cipher.ENCRYPT_MODE if encrypt else Cipher.DECRYPT_MODE, SecretKeySpec(_j(key), "AES"),
           GCMParameterSpec(128, _j(nonce)))
    c.updateAAD(_j(extra))
    try:
        return bytes(c.doFinal(_j(data)))
    except GeneralSecurityException as e:
        raise ValueError("wrong key") from e
