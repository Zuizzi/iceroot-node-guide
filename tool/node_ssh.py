"""IceRoot node tool - the SSH connection, with paramiko.

The Android app has its own node_ssh.py with the same names, on top of a Java library. Keep the two alike.
"""
import base64
import hashlib
import os
import socket
import time
from pathlib import Path

import paramiko
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import node_ops as ops    # node_ops imports this module; it is used only inside the functions


# ---------------------------------------------------------------- keys

def ensure_key(path) -> tuple:
    """Create an Ed25519 key pair if missing. Returns (path, public_key_line, created)."""
    path = Path(path)
    pub = path.with_name(path.name + ".pub")
    created = False
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        k = Ed25519PrivateKey.generate()
        priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                               serialization.NoEncryption())
        line = k.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                           serialization.PublicFormat.OpenSSH).decode()
        path.write_bytes(priv)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        pub.write_text(line + " iceroot-node-tool@" + socket.gethostname() + "\n")
        created = True
    if not pub.exists():
        k = paramiko.Ed25519Key.from_private_key_file(str(path))
        pub.write_text(f"{k.get_name()} {k.get_base64()} iceroot-node-tool\n")
    return path, pub.read_text().strip(), created


def load_key(path):
    """Load an RSA, ECDSA or Ed25519 private key in OpenSSH or PEM format (e.g. a provider .pem)."""
    try:
        return paramiko.PKey.from_path(str(path))
    except paramiko.PasswordRequiredException:
        raise RuntimeError(f"The key file {path} is protected with a passphrase; "
                           "use a key without a passphrase for this tool.")
    except FileNotFoundError:
        raise RuntimeError(f"No such file: {path}")


def public_of(text) -> str:
    """'type base64' of the public part of an unencrypted private key. Raises ValueError when it is none."""
    data = text.encode()
    try:
        load = serialization.load_ssh_private_key if "OPENSSH PRIVATE KEY" in text else serialization.load_pem_private_key
        return load(data, None).public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                          serialization.PublicFormat.OpenSSH).decode()
    except Exception as e:  # noqa: BLE001 - many kinds, one meaning
        raise ValueError("not a private key") from e


def fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


# ---------------------------------------------------------------- connection

class UnknownHost(Exception):
    def __init__(self, hostname, key):
        self.hostname, self.key = hostname, key
        super().__init__(f"Unknown server {hostname} ({key.get_name()} {fingerprint(key)})")


class _AskPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        raise UnknownHost(hostname, key)


def trust_host(hostname: str, key):
    hk = paramiko.HostKeys()
    p = ops.known_hosts_path()
    hk.load(str(p))
    hk.add(hostname, key.get_name(), key)
    hk.save(str(p))


class Shell:
    """An open terminal: bytes in, bytes out."""

    def __init__(self, chan):
        self.c = chan

    def read(self, ms):
        """What came within this time, b"" when nothing did, None when the connection has ended."""
        end = time.time() + ms / 1000
        while not self.c.recv_ready():
            if self.c.closed or self.c.eof_received:
                return None
            if time.time() > end:
                return b""
            time.sleep(.01)
        return self.c.recv(65536)

    def write(self, data):
        self.c.sendall(data)

    def resize(self, cols, rows):
        self.c.resize_pty(cols, rows)

    def close(self):
        self.c.close()


class Node:
    def __init__(self, host, port, user, key_path):
        self.host, self.port, self.user, self.key_path = host, int(port), user, str(key_path)
        self.client = None

    def _client(self):
        c = paramiko.SSHClient()
        c.load_host_keys(str(ops.known_hosts_path()))
        c.set_missing_host_key_policy(_AskPolicy())
        return c

    def connect(self, password=None, timeout=15):
        c = self._client()
        kw = dict(hostname=self.host, port=self.port, username=self.user, timeout=timeout,
                  banner_timeout=timeout, auth_timeout=timeout)
        if password is not None:
            kw.update(password=password, look_for_keys=False, allow_agent=False)
        else:
            kw.update(pkey=load_key(self.key_path), look_for_keys=False, allow_agent=False)
        c.connect(**kw)
        c.get_transport().set_keepalive(20)
        self.close()
        self.client = c
        return self

    def alive(self):
        t = self.client and self.client.get_transport()
        return bool(t and t.is_active())

    def close(self):
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
        self.client = None

    def run(self, script, on_line=None, stop=None, timeout=None, env_pre=True):
        """Run a bash script remotely. Streams lines to on_line. Returns (exit_code, output).

        timeout: seconds without any output after which the connection counts as dead."""
        if not self.alive():
            self.connect()
        chan = self.client.get_transport().open_session()
        chan.set_combine_stderr(True)
        if timeout:
            chan.settimeout(timeout)
        chan.exec_command("bash -s")
        chan.sendall((ops.EXTRA_PRE + (ops.PRE if env_pre else "") + "\n" + script + "\n").encode())
        chan.shutdown_write()
        buf, out = b"", []

        def emit(chunk):
            nonlocal buf
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for ln in lines:
                s = ln.decode("utf-8", "replace").rstrip("\r")
                out.append(s)
                if on_line:
                    on_line(s)
        heard = time.monotonic()
        while True:
            if timeout and time.monotonic() - heard > timeout:
                chan.close()
                raise TimeoutError(f"{self.host} does not answer")
            if stop is not None and stop.is_set():
                chan.close()
                return (-1, "\n".join(out))
            if chan.recv_ready():
                emit(chan.recv(65536))
                heard = time.monotonic()
            elif chan.eof_received or chan.closed:
                while chan.recv_ready():
                    emit(chan.recv(65536))
                break
            else:
                chan.status_event.wait(0.1)
                if chan.exit_status_ready():
                    time.sleep(0.05)  # let trailing output arrive before EOF check
        if buf:
            s = buf.decode("utf-8", "replace")
            out.append(s)
            if on_line:
                on_line(s)
        return chan.recv_exit_status(), "\n".join(out)

    def get(self, remote, local):
        sftp = self.client.open_sftp()
        try:
            sftp.get(remote, str(local))
        finally:
            sftp.close()

    def put_file(self, local, remote, mode=0o600):
        """Copy a local file to the server."""
        self.put_bytes(remote, Path(local).read_bytes(), mode)

    def put_bytes(self, remote, data, mode=0o600):
        """Write a file on the server; it is created private before any byte is written."""
        sftp = self.client.open_sftp()
        try:
            with sftp.file(remote, "wb") as f:
                f.chmod(mode)
                f.write(data)
            sftp.chmod(remote, mode)
        finally:
            sftp.close()

    def shell(self, cols, rows):
        """A terminal on the server."""
        if not self.alive():
            self.connect()
        return Shell(self.client.invoke_shell("xterm-256color", cols, rows))

    def put_text(self, remote, text, mode=0o755):
        sftp = self.client.open_sftp()
        try:
            with sftp.file(remote, "w") as f:
                f.write(text)
            sftp.chmod(remote, mode)
        finally:
            sftp.close()


# ---------------------------------------------------------------- settings file

def aes_gcm(encrypt, key, nonce, data, extra):
    """AES-256-GCM. Raises ValueError when the data was changed or the key is wrong."""
    try:
        return (AESGCM(key).encrypt if encrypt else AESGCM(key).decrypt)(nonce, data, extra)
    except InvalidTag as e:
        raise ValueError("wrong key") from e
