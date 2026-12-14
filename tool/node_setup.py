"""IceRoot Node Tool - automatic setup of a new relay on a fresh Ubuntu 24.04 VPS.

Runs the steps of the IceRoot testnet node guide over SSH: first as root (password from the
provider), then as the new user with the tool's SSH key. Every step can be run again safely,
so a failed setup continues with "Retry from failed step". An existing node key is never
overwritten.
"""
import re
import shlex
import time

import node_ops as ops

FALLBACK_TAG = "v0.2.0-testnet.1"
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
SEEDS = [
    ("2.31.201.27", "45924de95710292eecfb5a1df3ff0364c625bb7973f4a24c3a231f2db2ed8575"),
    ("2.31.191.43", "9c2db97363d6cade782193cfbd683ea8d96328c7a4d5b487a712da0109c52fbf"),
    ("89.167.66.184", "d0f5ba377208cb6cde06b22a71ea7c5dca709ed2ce36b13a3a6520d237f1dba3"),
]
APT = "-y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
REBOOT_WAIT = 25          # seconds before the first reconnect attempt (tests lower it)
RECONNECT_TIMEOUT = 300   # seconds


class SetupError(Exception):
    pass


def here_doc(name, value):
    """Shell snippet that reads one secret line into $name without putting it in argv."""
    if "\n" in value or "\r" in value:
        raise SetupError("Passwords cannot contain line breaks.")
    return f"IFS= read -r {name} <<'__SECRET__'\n{value}\n__SECRET__\n"


def peers_json():
    rows = ",\n".join(f'    {{ "ip": "{ip}", "port": 17668, "nodeId": "{nid}" }}' for ip, nid in SEEDS)
    return '{\n  "list": [\n' + rows + "\n  ]\n}\n"


class Setup:
    """p: host, port, admin_user (default root), admin_password, admin_key (optional key file),
    user, user_password, key (the tool's key), harden (bool)."""

    def __init__(self, p, log, state, ask_trust):
        self.p = p
        self.log, self.state, self.ask_trust = log, state, ask_trust
        self.root = None
        self.node = None
        self.tag = None
        self.result = {}
        self.steps = [
            ("connect_root", "Connect as admin", self.s_connect_root),
            ("check", "Check the server", self.s_check),
            ("update", "Update Ubuntu (no prompts)", self.s_update),
            ("user", "Create user, SSH key, linger", self.s_user),
            ("firewall", "Firewall: SSH + 17668/tcp", self.s_firewall),
            ("reboot", "Reboot and reconnect as user", self.s_reboot),
            ("download", "Download and verify release", self.s_download),
            ("install", "Install heartwood", self.s_install),
            ("config", "Config, join bundle, peers", self.s_config),
            ("key", "Create node key", self.s_key),
            ("service", "Start relay service", self.s_service),
            ("verify", "Verify chain and peers", self.s_verify),
            ("health", "Install health check", self.s_health),
        ]
        if p.get("harden"):
            self.steps.append(("harden", "Harden SSH (key login only)", self.s_harden))
        self.steps.append(("cleanup", "Clean up", self.s_cleanup))

    # ------------------------------------------------------------------ driver
    def admin(self):
        return (self.p.get("admin_user") or "root").strip()

    def validate(self):
        p = self.p
        if not USER_RE.match(self.admin()) and self.admin() != "root":
            raise SetupError("Admin user: the login your provider gave you, such as root or ubuntu.")
        if self.admin() == p.get("user"):
            raise SetupError("The new user must be different from the admin login.")
        if not p.get("host"):
            raise SetupError("Fill in the VPS address.")
        if not USER_RE.match(p.get("user", "")) or p["user"] == "root":
            raise SetupError("Username: lowercase letters, digits, - or _, starting with a letter "
                             "(not root).")
        if len(p.get("user_password", "")) < 8:
            raise SetupError("Choose a password of at least 8 characters for the new user.")

    def run(self, start=0, stop=None):
        """Run steps from index start. Returns index of the failed step, or None when done."""
        for i in range(start, len(self.steps)):
            sid, title, fn = self.steps[i]
            if stop is not None and stop.is_set():
                self.log("!! Setup stopped.")
                return i
            self.state(i, "run")
            self.log(f"\n>> Step {i + 1}/{len(self.steps)}: {title}")
            for attempt in range(2):
                try:
                    fn()
                    self.state(i, "ok")
                    break
                except ops.UnknownHost as e:
                    if attempt == 0 and self.ask_trust(e):
                        ops.trust_host(e.hostname, e.key)
                        continue
                    self.log("!! Server key not trusted. Setup stopped.")
                    self.state(i, "fail")
                    return i
                except Exception as e:  # noqa: BLE001
                    self.log("!! " + (str(e) or e.__class__.__name__))
                    self.state(i, "fail")
                    return i
        self.log("\n>> Setup complete.")
        return None

    def _run(self, node, script, what):
        rc, out = node.run(script, on_line=self.log)
        if rc != 0:
            raise SetupError(f"{what} failed (exit {rc}).")
        return out

    def _root(self):
        if not (self.root and self.root.alive()):
            self.s_connect_root()
        return self.root

    def _rootrun(self, script, what):
        """Run a script as root: directly when logged in as root, else through sudo."""
        if self.admin() == "root":
            return self._run(self._root(), script, what)
        if "\n__ROOT__\n" in "\n" + script + "\n":
            raise SetupError("internal: script contains the sudo delimiter")
        pw = self.p.get("admin_password") or ""
        unlock = ""
        if pw:
            unlock = here_doc("SUDOPW", pw) + (
                "printf '%s\\n' \"$SUDOPW\" | sudo -S -p '' -v 2>/dev/null || "
                "{ echo '!! The admin password was not accepted by sudo.'; exit 9; }\nunset SUDOPW\n")
        wrapped = (unlock +
                   "sudo -n true 2>/dev/null || { echo '!! sudo needs a password: fill in the admin "
                   "password.'; exit 9; }\n"
                   "sudo -H bash -s <<'__ROOT__'\n" + ops.EXTRA_PRE + script + "\n__ROOT__\n")
        return self._run(self._root(), wrapped, what)

    def _user(self):
        if not (self.node and self.node.alive()):
            self.node = ops.Node(self.p["host"], self.p["port"], self.p["user"], self.p["key"]).connect()
        return self.node

    # ------------------------------------------------------------------ root steps
    def s_connect_root(self):
        adm = self.admin()
        pw = self.p.get("admin_password") or None
        keyfile = self.p.get("admin_key") or self.p["key"]
        n = ops.Node(self.p["host"], self.p["port"], adm, keyfile)
        try:
            # a provider key file, if given, wins; otherwise the password; otherwise the tool's key
            n.connect(password=None if self.p.get("admin_key") else pw)
        except ops.UnknownHost:
            raise
        except Exception as e:  # noqa: BLE001
            if "Authentication" in str(e) or "not a valid" in str(e) or "No such file" in str(e):
                raise SetupError(f"Login as {adm} failed. Check the admin login and password (or key "
                                 "file) from your VPS provider.")
            raise
        self.root = n
        how = "key file" if self.p.get("admin_key") else ("password" if pw else "the tool's key")
        self.log(f"   connected to {adm}@{self.p['host']}:{self.p['port']} with {how}")
        if adm != "root":
            out = self._rootrun("echo ROOT-OK $(id -u)", "sudo check")
            if "ROOT-OK 0" not in out:
                raise SetupError(f"{adm} cannot run commands as root with sudo.")
            self.log(f"   {adm} can use sudo")

    def s_check(self):
        out = self._rootrun(r"""
. /etc/os-release
echo "os=$PRETTY_NAME"; echo "ver=$VERSION_ID"; echo "arch=$(uname -m)"; echo "cpu=$(nproc)"
echo "ram=$(awk '/MemTotal/ {printf "%.1f", $2/1048576}' /proc/meminfo)"
echo "disk=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
echo "users=$(awk -F: '$3>=1000 && $3<65534 {print $1}' /etc/passwd | tr '\n' ' ')"
""", "Server check")
        d = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
        if d.get("arch") != "x86_64":
            raise SetupError(f"heartwood needs an x86-64 server, this one is {d.get('arch')}.")
        if d.get("ver") != "24.04":
            raise SetupError(f"This setup is written for Ubuntu 24.04, the server runs {d.get('os')}.")
        warn = []
        if int(d.get("cpu") or 0) < 4:
            warn.append(f"{d.get('cpu')} CPUs (4 recommended)")
        if float(d.get("ram") or 0) < 7.5:
            warn.append(f"{d.get('ram')} GB RAM (8 recommended)")
        if int(d.get("disk") or 0) < 200:
            warn.append(f"{d.get('disk')} GB free disk (250 recommended)")
        for w in warn:
            self.log(f"   [WARN] {w}")
        others = [u for u in d.get("users", "").split() if u not in (self.p["user"], self.admin())]
        if others:
            self.log(f"   [WARN] the server already has users: {' '.join(others)} (not a fresh install?)")
        self.log("   server looks good" if not warn else "   continuing with the warnings above")

    def s_update(self):
        self._rootrun(f"""set -e
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a UCF_FORCE_CONFFOLD=1
apt-get update
apt-get {APT} full-upgrade
apt-get {APT} install curl tar jq gnupg chrony ufw netcat-openbsd
echo "   packages ready" """, "Ubuntu update")

    def s_user(self):
        u = self.p["user"]
        _, pub, _ = ops.ensure_key(self.p["key"])
        q, qu = shlex.quote(pub), shlex.quote(u)
        self._rootrun(here_doc("UPW", self.p["user_password"]) + f"""set -e
U={qu}
if id "$U" >/dev/null 2>&1; then echo "   user $U exists"; else adduser --disabled-password --gecos "" "$U" >/dev/null; echo "   user $U created"; fi
printf '%s:%s\\n' "$U" "$UPW" | chpasswd
unset UPW
usermod -aG sudo "$U"
H=$(getent passwd "$U" | cut -d: -f6)
install -d -m 700 -o "$U" -g "$U" "$H/.ssh"
touch "$H/.ssh/authorized_keys"
grep -qxF {q} "$H/.ssh/authorized_keys" || echo {q} >> "$H/.ssh/authorized_keys"
chown "$U:$U" "$H/.ssh/authorized_keys"; chmod 600 "$H/.ssh/authorized_keys"
loginctl enable-linger "$U"
echo "   sudo, SSH key and linger set" """, "Creating the user")

    def s_firewall(self):
        port = int(self.p["port"])
        extra = f"ufw allow {port}/tcp\n" if port != 22 else ""
        self._rootrun(f"""set -e
ufw allow OpenSSH
{extra}ufw allow 17668/tcp
ufw --force enable
ufw status""", "Firewall")

    def s_reboot(self):
        root = self._root()
        self.log("   rebooting the server (about a minute)")
        try:
            self._rootrun("nohup sh -c 'sleep 2; systemctl reboot' >/dev/null 2>&1 &", "Reboot")
        except Exception:  # noqa: BLE001
            pass
        root.close()
        self.root = None
        if self.node:
            self.node.close()
            self.node = None
        time.sleep(REBOOT_WAIT)
        t0 = time.time()
        last = None
        while time.time() - t0 < RECONNECT_TIMEOUT:
            try:
                self._user()
                break
            except ops.UnknownHost:
                raise
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(5)
        else:
            raise SetupError(f"The server did not come back within {RECONNECT_TIMEOUT // 60} minutes "
                             f"({last}). Check it in your provider's console, then Retry.")
        self.log(f"   back online, logged in as {self.p['user']} with the tool's key")
        out = self._run(self.node, """for i in $(seq 1 24); do
  [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] && { echo "   clock synchronized"; exit 0; }
  sleep 5
done
echo "   clock not synchronized yet"; exit 1""", "Clock check")
        return out

    # ------------------------------------------------------------------ user steps
    def _tag(self):
        if self.tag:
            return self.tag
        try:
            rel = ops.latest_release()
            self.tag = rel["tag"] if rel else FALLBACK_TAG
        except Exception as e:  # noqa: BLE001
            self.log(f"   could not reach GitHub ({e}); using {FALLBACK_TAG}")
            self.tag = FALLBACK_TAG
        return self.tag

    def s_download(self):
        tag = self._tag()
        if not re.fullmatch(r"v?[0-9A-Za-z.\-]+", tag):
            raise SetupError("Unexpected release tag " + tag)
        self.log(f"   release {tag}")
        self._run(self._user(), f"""set -euo pipefail
VER={shlex.quote(tag)}
BASE="{ops.DOWNLOAD_BASE}/$VER"
FILE="heartwood-$VER-x86_64-unknown-linux-gnu.tar.gz"
mkdir -p ~/heartwood-dl && cd ~/heartwood-dl
for f in "$FILE" SHA256SUMS SHA256SUMS.asc signing-key.asc join-bundle.tar.gz; do curl -fsSLO "$BASE/$f"; done
gpg --batch --quiet --import signing-key.asc 2>/dev/null
if ! gpg --batch --with-colons --fingerprint | grep -q "^fpr:::::::::{ops.SIGNING_FPR}:"; then
  echo "!! The release is not signed with the pinned IceRoot key. Stopping."; exit 2
fi
gpg --batch --verify SHA256SUMS.asc SHA256SUMS 2>&1 | grep -E 'Good signature' || {{ echo "!! Bad signature"; exit 3; }}
sha256sum -c --ignore-missing SHA256SUMS | tee sums.txt
grep -qF "$FILE: OK" sums.txt && grep -qF "join-bundle.tar.gz: OK" sums.txt
echo "$VER" > .release
echo "   signature and checksums verified" """, "Download and verification")

    def s_install(self):
        self._run(self._user(), """set -euo pipefail
cd ~/heartwood-dl
VER=$(cat .release)
tar -xzf "heartwood-$VER-x86_64-unknown-linux-gnu.tar.gz"
mkdir -p ~/.local/bin
install -m 755 heartwood ~/.local/bin/heartwood
grep -qF '.local/bin:$PATH' ~/.bashrc || echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
heartwood version --verbose | tee ver.txt
if grep -q 'features:' ver.txt && ! grep -q 'features: none' ver.txt; then
  echo "!! This build has extra features enabled and is not for the testnet."; exit 3
fi""", "Installing heartwood")

    def s_config(self):
        self._run(self._user(), f"""set -euo pipefail
C="$HOME/.config/heartwood/testnet"
if [ -e "$C" ]; then echo "   config exists, kept"; else heartwood config publish --network testnet; fi
chmod 700 "$HOME/.config/heartwood" "$C"
install -d -m 700 "$C/crypto"
tar -xzf ~/heartwood-dl/join-bundle.tar.gz -C "$C/crypto"
[ "$(tr -d ' \\n\\r\\t' < "$C/crypto/exceptions.json")" = "{{}}" ] || {{ echo "!! exceptions.json is not {{}}"; exit 3; }}
cat > "$C/peers.json" <<'EOF'
{peers_json()}EOF
[ "$(jq '.list | length' "$C/peers.json")" = 3 ]
echo "   join bundle and 3 seed peers in place" """, "Configuration")

    def s_key(self):
        out = self._run(self._user(), """set -euo pipefail
C="$HOME/.config/heartwood/testnet"; cd "$C"
if [ -f node.key ]; then
  echo "   existing node key kept"
  [ -f ~/heartwood-node.pass ] || { echo "!! node.key exists but ~/heartwood-node.pass is missing"; exit 3; }
else
  (umask 077; head -c 24 /dev/urandom | base64 > ~/heartwood-node.pass)
  heartwood key new node.key --passphrase-file ~/heartwood-node.pass
fi
heartwood config node-key --network testnet --keystore node.key
echo "NODEID $(heartwood config node-key --network testnet --show-node-id --passphrase-file ~/heartwood-node.pass | tail -1)"
""", "Node key")
        m = re.search(r"key id:\s*([0-9a-f]{64})", out)
        n = re.search(r"NODEID\s+([0-9a-f]{64})", out)
        if m:
            self.result["key_id"] = m.group(1)
        if not n:
            raise SetupError("Could not read the node ID.")
        self.result["node_id"] = n.group(1)
        self.log(f"   node ID {self.result['node_id']}")

    def s_service(self):
        self._run(self._user(), """set -euo pipefail
U=~/.config/systemd/user/heartwood-testnet-relay.service
[ -f "$U" ] || heartwood service install --role relay --network testnet
PF='--passphrase-file=%h/heartwood-node.pass'
grep -qF -- "$PF" "$U" || sed -i "s|^\\(ExecStart=.* --network=testnet\\)\\$|\\1 $PF|" "$U"
grep -F -- "$PF" "$U" >/dev/null || { echo "!! Could not add the passphrase file to ExecStart:"; grep ExecStart "$U"; exit 3; }
systemctl --user daemon-reload
systemctl --user enable --now $UNIT
sleep 5
systemctl --user is-active $UNIT""", "Starting the service")

    def s_verify(self):
        n = self._user()
        for _ in range(18):
            rc, out = n.run(ops.STATUS)
            d = ops.parse_status(out)
            if d.get("api_ok"):
                break
            time.sleep(5)
        else:
            raise SetupError("The node API did not answer within 90 seconds. Check Live logs in Monitor.")
        if not d.get("genesis_ok") or not d.get("chain_ok"):
            raise SetupError("The node reports a different genesis hash or chain ID. Stop and check the "
                             "join bundle against the official docs.")
        self.result.update(version=ops.parse_version(d.get("version")), height=d.get("height"))
        self.log(f"   genesis and chain ID 17668 match, height {d.get('height')}, "
                 f"{'synced' if d.get('synced') else 'syncing'}")
        if d.get("peers"):
            self.log(f"   {d['peers']} are responsive")

    def s_health(self):
        n = self._user()
        home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
        n.put_text(f"{home}/heartwood-health.sh", ops.health_script_text())
        n.run("grep -q 'alias health=' ~/.bashrc || "
              "echo \"alias health='~/heartwood-health.sh'\" >> ~/.bashrc", env_pre=False)
        n.run(ops.HEALTH, on_line=self.log)

    def s_harden(self):
        script = ops.sudo_script("""set -e
F=/etc/ssh/sshd_config.d/10-iceroot-hardening.conf
sudo rm -f "$F"
ROOT=$(sudo sshd -T 2>/dev/null | awk '$1=="permitrootlogin" {print $2}')
# never loosen: keep "no" or "forced-commands-only"; only "yes" becomes key-only
case "$ROOT" in yes|"") R='PermitRootLogin prohibit-password\\n';; *) R='';; esac
printf "PasswordAuthentication no\\nKbdInteractiveAuthentication no\\n$R" | sudo tee "$F" >/dev/null
sudo sshd -t
sudo systemctl reload ssh
echo "   password logins disabled; log in with the tool's key (root login: $(sudo sshd -T | awk '$1=="permitrootlogin" {print $2}'))" """)
        self._run(self._user(), ops.with_password(script, self.p["user_password"]), "SSH hardening")

    def s_cleanup(self):
        self._run(self._user(), "rm -rf ~/heartwood-dl; echo '   download folder removed'", "Clean up")
        self.result["finished"] = time.strftime("%Y-%m-%d %H:%M")

    def report(self):
        r, p = self.result, self.p
        return "\n".join([
            "IceRoot testnet relay - setup report",
            f"Date:        {r.get('finished', time.strftime('%Y-%m-%d %H:%M'))}",
            f"Server:      {p['host']}:{p['port']}",
            f"User:        {p['user']}",
            f"Release:     {self.tag or ''}",
            f"Version:     {r.get('version') or ''}",
            f"Node ID:     {r.get('node_id', '')}",
            f"Key ID:      {r.get('key_id', '')}",
            f"Genesis:     {ops.GENESIS}",
            "Chain ID:    17668",
            "Key files:   ~/.config/heartwood/testnet/node.key, ~/heartwood-node.pass",
            f"SSH:         key {p['key']}" + (", password logins disabled" if p.get("harden") else ""),
            "",
            "Unofficial community tool by Zuizzi. Not affiliated with IceRoot.",
        ]) + "\n"
