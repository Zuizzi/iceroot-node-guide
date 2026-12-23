"""IceRoot node tool - SSH connection and node operations (no GUI code here)."""
import base64
import hashlib
import json
import os
import re
import shlex
import socket
import sys
import time
import urllib.request
from pathlib import Path

import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

APP = "IceRootNodeTool"
UNIT = "heartwood-testnet-relay.service"
REPO = "iceroot-network/heartwood-core"
SIGNING_FPR = "53D39696212AC109D478F9E1F97F54EADC7EA44B"
GENESIS = "355df584875be7a1f2d5c581afc3e6cb161e70fc9ea114922336139c16a9f454"
CHAIN_ID = 17668
# Folder with bundled files (heartwood-health.sh, icon.ico); inside the .exe this is PyInstaller's folder.
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))

# Where release files are downloaded from (tests point this at a local server).
DOWNLOAD_BASE = "https://github.com/" + "iceroot-network/heartwood-core" + "/releases/download"

# Prepended to every remote script (empty in normal use; tests point PATH at stand-ins).
EXTRA_PRE = ""

# Every remote command starts with this, so systemctl --user and heartwood work over SSH.
PRE = ('export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
       'export PATH="$HOME/.local/bin:$PATH"; UNIT=' + UNIT + '; ')


# ---------------------------------------------------------------- local files

def app_dir() -> Path:
    base = os.environ.get("APPDATA") or os.path.join(Path.home(), ".config")
    d = Path(base) / APP
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_key_path() -> Path:
    return Path.home() / ".ssh" / "iceroot_node_ed25519"


def known_hosts_path() -> Path:
    p = app_dir() / "known_hosts"
    p.touch(exist_ok=True)
    return p


def load_config() -> dict:
    cfg = {"host": "", "port": 22, "user": "", "key": str(default_key_path()),
           "backup_db": False}
    try:
        cfg.update(json.loads((app_dir() / "config.json").read_text("utf-8")))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict):
    (app_dir() / "config.json").write_text(json.dumps(cfg, indent=2), "utf-8")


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


def fingerprint(key) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


# ---------------------------------------------------------------- SSH

class UnknownHost(Exception):
    def __init__(self, hostname, key):
        self.hostname, self.key = hostname, key
        super().__init__(f"Unknown server {hostname} ({key.get_name()} {fingerprint(key)})")


class _AskPolicy(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        raise UnknownHost(hostname, key)


def trust_host(hostname: str, key):
    hk = paramiko.HostKeys()
    p = known_hosts_path()
    hk.load(str(p))
    hk.add(hostname, key.get_name(), key)
    hk.save(str(p))


class Node:
    def __init__(self, host, port, user, key_path):
        self.host, self.port, self.user, self.key_path = host, int(port), user, str(key_path)
        self.client = None

    def _client(self):
        c = paramiko.SSHClient()
        c.load_host_keys(str(known_hosts_path()))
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
        chan.sendall((EXTRA_PRE + (PRE if env_pre else "") + "\n" + script + "\n").encode())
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
        """Copy a local file to the server; the file is created private before any byte is written."""
        sftp = self.client.open_sftp()
        try:
            data = Path(local).read_bytes()
            with sftp.file(remote, "wb") as f:
                f.chmod(mode)
                f.write(data)
            sftp.chmod(remote, mode)
        finally:
            sftp.close()

    def put_text(self, remote, text, mode=0o755):
        sftp = self.client.open_sftp()
        try:
            with sftp.file(remote, "w") as f:
                f.write(text)
            sftp.chmod(remote, mode)
        finally:
            sftp.close()


def install_key_with_password(host, port, user, password, pub_line) -> str:
    """Log in once with the password and add our public key to authorized_keys."""
    n = Node(host, port, user, "").connect(password=password)
    try:
        q = shlex.quote(pub_line)
        rc, out = n.run(
            "set -e; umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; "
            f"grep -qxF {q} ~/.ssh/authorized_keys || echo {q} >> ~/.ssh/authorized_keys; "
            "chmod 700 ~/.ssh; chmod 600 ~/.ssh/authorized_keys; echo KEY-INSTALLED",
            env_pre=False)
        if rc != 0 or "KEY-INSTALLED" not in out:
            raise RuntimeError("Could not add the key: " + out[-300:])
    finally:
        n.close()
    return "ok"


def sudo_script(inner: str) -> str:
    """Wrap a root command; the sudo password arrives through a here-doc, never in argv."""
    return ("IFS= read -r SUDOPW <<'__PW__'\n{pw}\n__PW__\n"
            "printf '%s\\n' \"$SUDOPW\" | sudo -S -p '' -v 2>/dev/null || "
            "{ echo 'Wrong sudo password.'; exit 9; }\nunset SUDOPW\n" + inner)


def with_password(script: str, password: str) -> str:
    if "\n__PW__" in password or "\n" in password:
        raise ValueError("Password contains a line break")
    return script.replace("{pw}", password, 1)


# ---------------------------------------------------------------- remote scripts

# /validator/list pages at most 100 per request (api.md, Paging): read every page and print one
# answer with all validators. On an HTTP error the API's JSON error is printed and the exit is 22.
VALIDATOR_LIST = r"""O=0; ALL='[]'; R=''
while :; do
  R=$(curl -sS --fail-with-body -m 20 -X POST http://127.0.0.1:17669/api/validator/list \
    -H 'content-type: application/json' \
    -d '{"network_identifier":{"blockchain":"iceroot","network":"testnet"},"offset":'"$O"',"limit":100}') \
    || { echo "$R" | tail -c 400; exit 22; }
  ALL=$(printf '%s' "$R" | jq -c --argjson a "$ALL" '$a + (.validators // [])') || exit 23
  N=$(printf '%s' "$R" | jq -r '.next_offset // empty')
  [ -n "$N" ] && [ "$N" -gt "$O" ] || break
  O=$N
done
printf '%s' "$R" | jq -c --argjson v "$ALL" '.validators = $v | del(.next_offset)'
"""


# The slow commands start first and side by side; their answers are read further down. </dev/null: bash reads
# this script from its stdin, and none of them may take a part of it.
STATUS = r"""
exec 3< <(heartwood version --verbose 2>/dev/null </dev/null)
exec 4< <(curl -fsS -m 5 -X POST -H 'Content-Type: application/json' \
  -d '{"network_identifier": {"blockchain": "iceroot", "network": "testnet"}}' \
  http://127.0.0.1:17669/api/network/status 2>/dev/null </dev/null | tr -d '\n')
exec 5< <(journalctl --user -u $UNIT --since -10min --no-pager 2>/dev/null </dev/null \
  | grep -oE '[0-9]+ of [0-9]+ peers on the network' | tail -1)
exec 6< <(journalctl --user -u $UNIT --since -30min --no-pager 2>/dev/null </dev/null \
  | grep -oE 'Median Network Height: [0-9]+' | tail -1 | grep -oE '[0-9]+$')
exec 7< <(timedatectl show -p NTPSynchronized --value 2>/dev/null </dev/null)
kv() { printf '%s=%s\n' "$1" "$2"; }
kv active "$(systemctl --user is-active $UNIT 2>/dev/null)"
kv enabled "$(systemctl --user is-enabled $UNIT 2>/dev/null)"
kv since "$(systemctl --user show -p ActiveEnterTimestamp --value $UNIT 2>/dev/null)"
kv restarts "$(systemctl --user show -p NRestarts --value $UNIT 2>/dev/null)"
M="$(systemctl --user show -p ActiveEnterTimestampMonotonic --value $UNIT 2>/dev/null)"
kv up_s "$(awk -v m="${M:-0}" 'm > 0 {print int($1 - m / 1e6)}' /proc/uptime)"
V="$(cat <&3)"
kv version "$(printf '%s\n' "$V" | head -1)"
kv release "$(printf '%s\n' "$V" | sed -n 's/^release: *//p' | head -1)"
kv forger "$(systemctl --user is-active heartwood-testnet-forger.service 2>/dev/null)"
kv api "$(cat <&4)"
kv peers "$(cat <&5)"
kv netheight "$(cat <&6)"
kv disk "$(df --output=pcent "$HOME" | tail -1 | tr -dc 0-9)"
kv mem "$(free -h | awk '/^Mem:/ {print $3 " of " $2}')"
kv uptime "$(uptime -p)"
kv reboot "$([ -f /var/run/reboot-required ] && echo yes || echo no)"
kv health "$([ -x "$HOME/heartwood-health.sh" ] && echo yes || echo no)"
kv ntp "$(cat <&7)"
"""

HEALTH = 'if [ -x "$HOME/heartwood-health.sh" ]; then "$HOME/heartwood-health.sh"; ' \
         'else echo "Health check not installed. Use Install health check."; exit 3; fi'

# testnet's network.json and milestones.json are built into every release; a copy left in crypto/ by an
# older join bundle must equal the new release's bytes, or the new binary refuses to start. Move the
# copies aside before an update (the release carries them) and put them back if the update fails.
BUILTIN_ASIDE = r"""
C="$HOME/.config/heartwood/testnet/crypto"; ASIDE=""
for f in milestones.json network.json; do
  if [ -f "$C/$f" ]; then mv "$C/$f" "$C/$f.pre-update"; ASIDE="$ASIDE $f"; fi
done
[ -n "$ASIDE" ] && echo ">> Moved aside (built into the release on testnet):$ASIDE"
restore_aside() { for f in $ASIDE; do [ -f "$C/$f" ] || mv "$C/$f.pre-update" "$C/$f"; done; }
"""
# An update must not end with the connection: a relay it had stopped would stay stopped. So it runs in a session of
# its own on the server, and the tool only follows its log. Exit 97: another one is still running.
JOB_DIR = 'J="$HOME/.cache/iceroot-node-tool"; '
FOLLOW = JOB_DIR + r"""
P="$(cat "$J/pid" 2>/dev/null)"
[ -n "$P" ] && tail -n +"$((SEEN + 1))" -s 0.5 --pid="$P" -f "$J/log" 2>/dev/null
exit "$(cat "$J/rc" 2>/dev/null || echo 98)"
"""


def detached(script: str) -> str:
    """Shell text that starts script on the server, apart from this connection, and follows its output."""
    return JOB_DIR + r"""
mkdir -p -m 700 "$J"
if [ -f "$J/pid" ] && [ ! -f "$J/rc" ] && kill -0 "$(cat "$J/pid")" 2>/dev/null; then
  echo "!! An upgrade started earlier is still running on this server. Wait for it to end."; exit 97
fi
rm -f "$J/rc" "$J/pid"; : > "$J/log"
cat > "$J/job.sh" <<'__JOB__'
""" + EXTRA_PRE + PRE + "\n" + script + r"""
__JOB__
setsid bash -c 'bash "$1/job.sh"; echo $? > "$1/rc.new"; mv "$1/rc.new" "$1/rc"' job "$J" > "$J/log" 2>&1 </dev/null &
echo $! > "$J/pid"
SEEN=0
""" + FOLLOW


def run_detached(node, script, on_line=None, tries=20, pause=6):
    """Run script with detached(). When the connection drops, connect again and go on reading. Returns the exit code."""
    seen = 0

    def line(s):
        nonlocal seen
        seen += 1
        if on_line:
            on_line(s)
    rc, _ = node.run(detached(script), on_line=line)
    while rc == -1 and tries > 0:   # -1: the connection ended before the script did
        tries -= 1
        if on_line:
            on_line("!! Connection lost. The upgrade goes on on the server; connecting again...")
        time.sleep(pause)
        try:
            node.close()
            rc, _ = node.run(f"SEEN={seen}\n" + FOLLOW, on_line=line)
        except Exception as e:  # noqa: BLE001 - no network yet: try again
            if on_line:
                on_line(f"   {e}")
    return rc


# heartwood 0.2.0 does not open a role's passphrase file before it stops the role. Look before anything stops.
PASS_CHECK = r"""
for r in relay forger; do
  systemctl --user is-active --quiet heartwood-testnet-$r.service || continue
  P="$(systemctl --user cat heartwood-testnet-$r.service 2>/dev/null \
    | sed -n 's/^ExecStart=.*--passphrase-file[= ]"\{0,1\}\([^" ]*\).*/\1/p' | tail -1)"
  P="${P//%h/$HOME}"
  if [ -n "$P" ] && [ ! -s "$P" ]; then
    echo "!! The $r's passphrase file $P is missing or empty: it could not start again. Nothing was changed."; exit 5
  fi
done
"""
# --restart-relay, never --restart: since 0.2.1 the latter also starts stopped forgers, for example the unit left
# behind on the relay's server after a move, beside the validator's real forger. A running forger here is included.
UPDATE_RELAY = "heartwood update --network testnet --to {tag} --yes --restart-relay --sync-timeout 30m"
LOGS = "journalctl --user -u $UNIT -f -n 60 --no-pager -o cat"

START_S = 180   # how long a relay without an API answer counts as starting

RESTART = """set -e
echo ">> Restarting relay"
systemctl --user restart $UNIT
sleep 4
systemctl --user is-active $UNIT
systemctl --user status $UNIT --no-pager -l -n 8 | tail -n 8"""

STOP = 'echo ">> Stopping relay"; systemctl --user stop $UNIT; systemctl --user is-active $UNIT || true'
START = 'echo ">> Starting relay"; systemctl --user start $UNIT; sleep 3; systemctl --user is-active $UNIT'

RESET_DB = """set -euo pipefail
DB="$HOME/.local/share/heartwood/testnet/database"
echo ">> Stopping relay"
systemctl --user stop $UNIT
echo ">> Deleting $DB"
rm -rf "$DB"
echo ">> Starting relay (it will re-sync from the network)"
systemctl --user start $UNIT
sleep 4
systemctl --user is-active $UNIT
echo ">> Reset done. The node key in ~/.config/heartwood was not touched."
"""

APT_OPTS = "-y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
UPDATE_UBUNTU = sudo_script(f"""set -e
echo ">> apt-get update"
sudo env DEBIAN_FRONTEND=noninteractive apt-get update
echo ">> apt-get full-upgrade (no prompts, existing config files kept)"
sudo env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a UCF_FORCE_CONFFOLD=1 \\
  apt-get {APT_OPTS} full-upgrade
sudo apt-get -y autoremove
if [ -f /var/run/reboot-required ]; then echo ">> REBOOT NEEDED"; else echo ">> No reboot needed"; fi
""")

REBOOT = sudo_script('echo ">> Rebooting server now"; sudo systemctl reboot')

UPGRADE = r"""set -euo pipefail
VER=__VER__
BACKUP_DB=__BACKUP__
FPR=__FPR__
BASE="__BASE__/$VER"
FILE="heartwood-$VER-x86_64-unknown-linux-gnu.tar.gz"
FORGER=heartwood-testnet-forger.service
FORGER_ON=0
systemctl --user is-active --quiet $FORGER && FORGER_ON=1
backup_db() {
  [ -d "$HOME/.local/share/heartwood/testnet/database" ] || { echo ">> No database yet, nothing to back up"; return 0; }
  B="$HOME/heartwood-db-backup-$(date +%Y%m%d-%H%M).tar.gz"
  echo ">> Backing up database to $B"
  tar -czf "$B" -C "$HOME/.local/share/heartwood/testnet" database
}
show_journal() {
  echo "!! The relay did not stay up. Its last log lines:"
  journalctl --user -u $UNIT --since "-10 min" --no-pager -o cat 2>/dev/null | tail -n 40 || true
  systemctl --user status $UNIT --no-pager 2>/dev/null | head -n 12 || true
}
start_roles() {
  if [ "$FORGER_ON" = 1 ]; then
    echo ">> Starting relay, waiting for sync, then the forger"
    heartwood start all --network testnet --forger
  else
    echo ">> Starting relay"
    heartwood start relay --network testnet
  fi
}
[ "$FORGER_ON" = 1 ] && echo ">> Forger running on this host: it is stopped first and started after the relay's sync"

__PASS_CHECK__
if heartwood update --help >/dev/null 2>&1; then
__ASIDE__
  # testnet.3 and later: signed update with automatic rollback, built into heartwood
  echo ">> Upgrading with heartwood update (signature check, restart in order, rollback if the relay fails)"
  if [ "$BACKUP_DB" = 1 ]; then
    echo ">> Stopping all roles for the database backup"
    heartwood stop all --network testnet
    backup_db
    heartwood update --network testnet --to "$VER" --yes --no-restart || { RC=$?; restore_aside; exit $RC; }
    start_roles
  else
    __UPDATE__ || { RC=$?; show_journal; restore_aside; exit $RC; }
  fi
  heartwood version --verbose || true
  if ls "$HOME"/.local/share/*/testnet/indexer/index.sqlite >/dev/null 2>&1; then
    echo "!! This server also has an indexer. This tool does not manage it, and since v0.2.1 its index must be rebuilt:"
    echo "!! https://docs.iceroot.com/network/upgrade-to-0-2-1/ (read it before you delete anything)"
  fi
  echo ">> Upgrade to $VER done. Undo: heartwood update --network testnet --rollback"
  exit 0
fi

# by hand: the installed heartwood has no update command yet (testnet.2 and earlier)
D="$(mktemp -d "$HOME/heartwood-upgrade.XXXXXX")"
trap 'cd "$HOME"; rm -rf "$D"' EXIT
cd "$D"
echo ">> Downloading $VER"
for f in "$FILE" SHA256SUMS SHA256SUMS.asc signing-key.asc; do curl -fsSLO "$BASE/$f"; done
echo ">> Checking the signing key"
export GNUPGHOME="$D/gnupg"; mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --import signing-key.asc 2>/dev/null
if ! gpg --batch --with-colons --fingerprint | grep -q "^fpr:::::::::$FPR:"; then
  echo "!! The release is signed with a different key than the one pinned in this tool."
  echo "!! Stopping. Check the IceRoot announcement before upgrading by hand."; exit 2
fi
echo ">> Verifying signature and checksum"
gpg --batch --verify SHA256SUMS.asc SHA256SUMS 2>&1 | grep -E 'Good signature|BAD' || true
gpg --batch --verify SHA256SUMS.asc SHA256SUMS 2>/dev/null
sha256sum -c --ignore-missing SHA256SUMS | grep -F "$FILE: OK"
tar -xzf "$FILE"
./heartwood version --verbose | tee ver.txt
if grep -q 'features:' ver.txt && ! grep -q 'features: none' ver.txt; then
  echo "!! This build has extra features enabled and is not for the testnet. Stopping."; exit 3
fi
if grep -q '^release:' ver.txt && ! grep -qx "release: $VER" ver.txt; then
  echo "!! The binary says it is another release than $VER. Stopping."; exit 3
fi
if [ "$FORGER_ON" = 1 ]; then echo ">> Stopping forger"; systemctl --user stop $FORGER; fi
echo ">> Stopping relay"
systemctl --user stop $UNIT
[ "$BACKUP_DB" = 1 ] && backup_db
cp -p "$HOME/.local/bin/heartwood" "$HOME/.local/bin/heartwood.prev"
install -m 755 heartwood "$HOME/.local/bin/heartwood"
if ./heartwood start --help >/dev/null 2>&1; then
  start_roles   # first start through heartwood, so it knows the units for later updates
else
  systemctl --user start $UNIT
  [ "$FORGER_ON" = 1 ] && systemctl --user start $FORGER
fi
sleep 6
if ! systemctl --user is-active --quiet $UNIT; then
  echo "!! The new version did not start. Rolling back to the previous binary."
  show_journal
  install -m 755 "$HOME/.local/bin/heartwood.prev" "$HOME/.local/bin/heartwood"
  systemctl --user start $UNIT; exit 4
fi
heartwood version --verbose || true
echo ">> Upgrade to $VER done. The previous binary is kept as ~/.local/bin/heartwood.prev"
echo ">> From now on heartwood can update itself: heartwood update --network testnet --restart-relay"
"""


def upgrade_script(tag: str, backup_db: bool) -> str:
    if not re.fullmatch(r"v?[0-9A-Za-z.\-]+", tag):
        raise ValueError("Unexpected release tag: " + tag)
    return (UPGRADE.replace("__VER__", shlex.quote(tag))
            .replace("__BACKUP__", "1" if backup_db else "0").replace("__FPR__", SIGNING_FPR)
            .replace("__BASE__", DOWNLOAD_BASE).replace("__ASIDE__", BUILTIN_ASIDE)
            .replace("__PASS_CHECK__", PASS_CHECK).replace("__UPDATE__", UPDATE_RELAY.format(tag='"$VER"')))


def health_script_text() -> str:
    return (HERE / "heartwood-health.sh").read_text("utf-8")


# ---------------------------------------------------------------- parsing

def parse_status(out: str) -> dict:
    d = {}
    for ln in out.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            d[k.strip()] = v.strip()
    api = {}
    try:
        api = json.loads(d.get("api") or "{}")
    except ValueError:
        pass
    ss = api.get("sync_status") or {}
    d["synced"] = ss.get("synced")
    d["height"] = ss.get("current_index")
    d["target"] = ss.get("target_index")
    d["stage"] = ss.get("stage")
    ua = (api.get("metadata") or {}).get("unknown_activation")
    d["activation"] = ua if isinstance(ua, dict) else None   # an upgrade of the network this heartwood does not know
    d["genesis_ok"] = (api.get("genesis_block_identifier") or {}).get("hash") == GENESIS if api else None
    d["chain_ok"] = (api.get("metadata") or {}).get("chain_id") == CHAIN_ID if api else None
    d["api_ok"] = bool(api)
    d["running"] = (api.get("metadata") or {}).get("release")   # the release the relay's process runs, not the file
    # the API opens some seconds after the start. A relay that systemd had to restart by itself is no normal start.
    up = d.get("up_s") or ""
    d["starting"] = (d.get("active") == "active" and not api and up.isdigit() and int(up) < START_S
                     and d.get("restarts") in ("0", "", None))
    return d


VER_RE = re.compile(r"v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)")


def parse_version(text: str):
    m = VER_RE.search(text or "")
    return m.group(1) if m else None


def _key(v: str):
    """Sort key for versions like 0.1.0-testnet.2 (pre-release tags compared piece by piece)."""
    core, _, pre = v.lstrip("v").partition("-")
    nums = tuple(int(x) for x in core.split("."))
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-]", pre) if p)
    return nums, (1,) if not pre else (0,), parts


def installed_version(d):
    """Installed heartwood version from a status dict: the release stamp (testnet.3 and later) when
    there is one, else the first line of `heartwood version`."""
    if not d:
        return None
    rel = parse_version(d.get("release") or "")
    if rel:
        return rel
    v = parse_version(d.get("version") or "")
    # testnet.2 and earlier print only "0.1.0" and have no release stamp: older than any testnet release
    return f"{v}-testnet.0" if v and "-" not in v else v


def upgrade_result(d: dict, before, want: str):
    """(ok, sentence) for one node after an upgrade to want, from its status read afterwards."""
    now = installed_version(d)
    if not now:
        return False, "does not answer, so its version is unknown"
    if now != want:
        return False, f"still on {now}, not upgraded"
    said = f"already on {now}" if before == now else f"{before or 'unknown'} -> {now}"
    if d.get("active") != "active":
        return False, f"{said}, but it is not running"
    run = parse_version(d.get("running") or "")
    if run and run != want:
        return False, f"{said}, but the running process is still {run}. Restart it"
    return True, f"{said}, running"


def is_newer(latest: str, installed: str) -> bool:
    try:
        return _key(latest) > _key(installed)
    except (ValueError, AttributeError):
        return False


def latest_release(include_pre=True, opener=None):
    """Newest testnet release from GitHub: dict(tag, url, published, name) or None."""
    url = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": APP})
    with (opener or urllib.request.urlopen)(req, timeout=15) as r:
        rels = json.loads(r.read().decode())
    best = None
    for rel in rels:
        if rel.get("draft") or (rel.get("prerelease") and not include_pre):
            continue
        tag = rel.get("tag_name", "")
        if "testnet" not in tag:
            continue
        assets = {a.get("name") for a in rel.get("assets", [])}
        if f"heartwood-{tag}-x86_64-unknown-linux-gnu.tar.gz" not in assets:
            continue
        v = parse_version(tag)
        if v and (best is None or _key(v) > _key(best["version"])):
            best = {"tag": tag, "version": v, "url": rel.get("html_url", ""),
                    "published": (rel.get("published_at") or "")[:10], "name": rel.get("name") or tag}
    return best


def ssh_command(host, port, user, key):
    return ["ssh", "-i", str(key), "-p", str(port), "-o", f"UserKnownHostsFile={known_hosts_path()}",
            "-o", "IdentitiesOnly=yes", f"{user}@{host}"]


def is_windows():
    return sys.platform.startswith("win")
