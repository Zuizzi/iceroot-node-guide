"""IceRoot Node Tool - automatic setup and monitoring of a forger on its own VPS.

The forger holds the validator's consensus key, opens no port, keeps no chain and signs the blocks
that are due through its relay. This module turns a fresh Ubuntu 24.04 VPS into that forger:

1. the same base steps as the relay (user, firewall, reboot, verified download, join bundle), with a
   firewall that only lets SSH in;
2. a private link to a relay set up with this tool: a WireGuard tunnel (relay 10.90.0.1, forger
   10.90.0.2) or the two public addresses;
3. the files the official guide asks to copy, copied for you: the wallet's consensus key and its
   passphrase to the forger, optionally the registered node key to the relay, the forger's address in
   the relay's `remoteAccess`, and the relay's address, port and node ID in the forger's `relays`;
4. `config forger`, the key id checked against the chain, and the systemd unit. A validator with no
   signing record gets `--never-signed ADDRESS` (heartwood v0.1.0-testnet.5 and later); the monitor
   drops the flag again once the first signature has written the record.

Steps follow docs.iceroot.com/validators/start/ and heartwood-core docs/operating.md (sections 7, 9, 14).
Every step can be repeated. An existing key, passphrase file or signing record is never overwritten.
"""
import json
import re
import shlex
import time

import node_net as net
import node_ops as ops
import node_setup as setup

ADDR_RE = re.compile(rf"^{net.TESTNET.prefix}1[02-9ac-hj-np-z]{{20,120}}$")
KEYFILE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}\.key$")
WG_IF = "wg-iceroot"
WG_PORT = 51820
WG_RELAY_IP = "10.90.0.1"
WG_FORGER_IP = "10.90.0.2"
P2P_PORT = net.TESTNET.p2p
FORGER_UNIT = "heartwood-testnet-forger.service"
CONF = "$HOME/.config/heartwood/testnet"
DATA = "$HOME/.local/share/heartwood/testnet"
RECORD_DIR = DATA + "/forger/signing-record-by-validator"
PASS_FILE = "$HOME/heartwood-forger.pass"
RELAY_VPASS = "$HOME/heartwood-node.pass"
MIN_NEVER_SIGNED = "0.1.0-testnet.5"   # first release whose units accept --never-signed ADDRESS

LOOPBACK = ["127.0.0.1", "::ffff:127.0.0.1", "::1"]


def remote_access_jq(ip):
    """jq program that adds ip to the relay profile's heartwood-p2p remoteAccess (loopback kept)."""
    lb = json.dumps(LOOPBACK)
    return ('.relay.plugins |= map(if .package == "heartwood-p2p" then '
            f'.options = ((.options // {{}}) | .remoteAccess = ((.remoteAccess // {lb}) '
            f'| if index(["{ip}"]) then . else . + ["{ip}"] end)) else . end)')


def relays_jq(address, node_id, local=""):
    """jq program that points the forger profile's heartwood-forger entry at one relay."""
    rel = json.dumps([{"address": address, "port": P2P_PORT, "nodeId": node_id}])
    loc = f', localAddress: "{local}"' if local else ""
    return ('.forger.plugins |= map(if .package == "heartwood-forger" then '
            f'.options = ((.options // {{}}) + {{relays: {rel}{loc}}}) else . end)')


def wg_conf(address, private_key_path, peer_pub, peer_ip, listen=False, endpoint=None):
    """wg-quick config text; the private key is read from its file at start (never in the text)."""
    lines = ["[Interface]", f"Address = {address}/24"]
    if listen:
        lines.append(f"ListenPort = {WG_PORT}")
    lines += [f"PostUp = wg set %i private-key {private_key_path}", "",
              "[Peer]", f"PublicKey = {peer_pub}", f"AllowedIPs = {peer_ip}/32"]
    if endpoint:
        lines += [f"Endpoint = {endpoint}:{WG_PORT}", "PersistentKeepalive = 25"]
    return "\n".join(lines) + "\n"


WG_KEYGEN = f"""set -e
export DEBIAN_FRONTEND=noninteractive
command -v wg >/dev/null || {{ apt-get update -qq; apt-get -y install wireguard-tools >/dev/null; }}
install -d -m 700 /etc/wireguard
[ -s /etc/wireguard/{WG_IF}.key ] || (umask 077; wg genkey > /etc/wireguard/{WG_IF}.key)
chmod 600 /etc/wireguard/{WG_IF}.key
echo "WGPUB $(wg pubkey < /etc/wireguard/{WG_IF}.key)"
"""


def wg_up_script(conf_text, extra=""):
    return f"""set -e
cat > /etc/wireguard/{WG_IF}.conf <<'__WG__'
{conf_text}__WG__
chmod 600 /etc/wireguard/{WG_IF}.conf
{extra}
systemctl enable wg-quick@{WG_IF} >/dev/null 2>&1
systemctl restart wg-quick@{WG_IF}
wg show {WG_IF} | sed -n '1,8p'
"""


# ---------------------------------------------------------------- forger status (monitor)

# slow commands side by side, as in node_ops.STATUS
FORGER_STATUS = r"""
F=heartwood-testnet-forger.service
exec 3< <(heartwood version --verbose 2>/dev/null </dev/null)
exec 4< <(journalctl --user -u $F --since -30min --no-pager -o cat 2>/dev/null </dev/null)
exec 5< <(journalctl --user -u $F --since -24h --no-pager -o cat 2>/dev/null </dev/null | grep -ciE 'forged (a |new )?block|block\.forged')
exec 6< <(timedatectl show -p NTPSynchronized --value 2>/dev/null </dev/null)
kv() { printf '%s=%s\n' "$1" "$2"; }
U="$HOME/.config/systemd/user/$F"
kv active "$(systemctl --user is-active $F 2>/dev/null)"
kv enabled "$(systemctl --user is-enabled $F 2>/dev/null)"
kv since "$(systemctl --user show -p ActiveEnterTimestamp --value $F 2>/dev/null)"
kv restarts "$(systemctl --user show -p NRestarts --value $F 2>/dev/null)"
V="$(cat <&3)"
kv version "$(printf '%s\n' "$V" | head -1)"
kv release "$(printf '%s\n' "$V" | sed -n 's/^release: *//p' | head -1)"
kv unit "$([ -f "$U" ] && echo yes || echo no)"
kv never_signed "$(grep -q -- '--never-signed' "$U" 2>/dev/null && echo yes || echo no)"
R="$HOME/.local/share/heartwood/testnet/forger/signing-record-by-validator"
N=$(ls "$R"/*.json 2>/dev/null | wc -l)
kv records "$N"
kv record_age "$([ "$N" -gt 0 ] && echo $(( $(date +%s) - $(stat -c %Y $(ls -t "$R"/*.json | head -1)) )))"
kv validator "$(jq -r '.validators[0].address // empty' "$HOME/.config/heartwood/testnet/validators.json" 2>/dev/null)"
kv keyid "$(jq -r '.validators[0].consensus.keyId // empty' "$HOME/.config/heartwood/testnet/validators.json" 2>/dev/null)"
kv relays "$(jq -c '[.forger.plugins[] | select(.package=="heartwood-forger") | .options.relays[]? | .address + ":" + (.port|tostring)]' "$HOME/.config/heartwood/testnet/app.json" 2>/dev/null)"
RIP="$(jq -r '.forger.plugins[] | select(.package=="heartwood-forger") | .options.relays[0].address // empty' "$HOME/.config/heartwood/testnet/app.json" 2>/dev/null)"
kv link "$([ -n "$RIP" ] && (timeout 4 bash -c "</dev/tcp/$RIP/17668" 2>/dev/null && echo up || echo down))"
L="$(sed $'s/\x1b\\[[0-9;]*m//g' <&4)"
# only what stops the signing, and only when no block was made after it ("Connection refused" is the relay link)
kv refuse "$(printf '%s\n' "$L" | awk '/forged a new block/ {r = ""}
  /forger is linked to the relay/ {if (r ~ /refused the link of validator/) r = ""}
  /will not sign|signs nothing for the validator|relay refused the round|refused the link of validator/ {r = $0}
  END {print r}' | cut -c1-300)"
kv norecord "$(printf '%s\n' "$L" | grep -c 'has no signing record')"
kv forged "$(cat <&5)"
kv lastlog "$(printf '%s\n' "$L" | tail -1 | cut -c1-200)"
kv disk "$(df --output=pcent "$HOME" | tail -1 | tr -dc 0-9)"
kv mem "$(free -h | awk '/^Mem:/ {print $3 " of " $2}')"
kv uptime "$(uptime -p)"
kv reboot "$([ -f /var/run/reboot-required ] && echo yes || echo no)"
kv ntp "$(cat <&6)"
"""

FORGER_LOGS = f"journalctl --user -u {FORGER_UNIT} -f -n 60 --no-pager -o cat"
FORGER_RESTART = f"""set -e
echo ">> Restarting forger"
heartwood restart forger --network testnet || systemctl --user restart {FORGER_UNIT}
sleep 3
systemctl --user is-active {FORGER_UNIT}"""
FORGER_STOP = f'echo ">> Stopping forger"; heartwood stop forger --network testnet || systemctl --user stop {FORGER_UNIT}'
FORGER_START = f'echo ">> Starting forger"; heartwood start forger --network testnet; sleep 3; systemctl --user is-active {FORGER_UNIT}'
FORGER_DOCTOR = "heartwood doctor --network testnet --check forger.signing-record --validator {addr}; " \
                "heartwood doctor --network testnet --check forger.hosts --check forger.start-errors || true"


def parse_forger_status(out):
    d = {}
    for ln in out.splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            d[k.strip()] = v.strip()
    d["records"] = int(d.get("records") or 0) if (d.get("records") or "0").isdigit() else 0
    d["record_age"] = int(d["record_age"]) if (d.get("record_age") or "").isdigit() else None
    d["norecord"] = int(d.get("norecord") or 0) if (d.get("norecord") or "0").isdigit() else 0
    d["forged"] = int(d.get("forged") or 0) if (d.get("forged") or "0").isdigit() else 0
    return d


def signing_state(d):
    """(key, text) for the forger's first-signature state, from a parsed forger status.

    first   : no record yet, the unit carries --never-signed (waiting for the first block)
    missing : no record and no --never-signed: the forger will refuse to sign (the reported issue)
    drop    : a record exists and the unit still carries --never-signed: reinstall without it
    ok      : a record exists and the unit is normal
    """
    rec, flag = d.get("records", 0) > 0, d.get("never_signed") == "yes"
    if not rec and flag:
        return "first", "Waiting for the first signature (--never-signed is on)."
    if not rec:
        return "missing", ("No signing record: the forger will not sign. A validator that never signed needs "
                           "--never-signed for its first block (Forger > Fix first start).")
    if flag:
        return "drop", "First block signed: the signing record exists. --never-signed can be removed now."
    return "ok", "Signing record present."


def reinstall_unit_script(address=None):
    """Reinstall the forger unit, with --never-signed ADDRESS when address is given."""
    ns = f" --never-signed {shlex.quote(address)}" if address else ""
    return f"""set -euo pipefail
heartwood service install --role forger --network testnet --passphrase-file "{PASS_FILE}"{ns}
grep -E '^ExecStart=' "$HOME/.config/systemd/user/{FORGER_UNIT}"
systemctl --user daemon-reload
systemctl --user restart {FORGER_UNIT}
sleep 3
systemctl --user is-active {FORGER_UNIT}
heartwood status forger --network testnet || true
"""


DROP_NEVER_SIGNED = f"""set -euo pipefail
R="{RECORD_DIR}"
ls "$R"/*.json >/dev/null 2>&1 || {{ echo "!! No signing record yet: keep --never-signed until the first block."; exit 3; }}
A="$(jq -r '.validators[0].address' "{CONF}/validators.json")"
heartwood doctor --network testnet --check forger.signing-record --validator "$A" | tee /tmp/hw-doctor.$$
grep -q '^PASS' /tmp/hw-doctor.$$ && ! grep -q '^WARN\\|^FAIL' /tmp/hw-doctor.$$ \\
  || {{ rm -f /tmp/hw-doctor.$$; echo "!! The doctor does not pass the signing record yet; --never-signed kept."; exit 3; }}
rm -f /tmp/hw-doctor.$$
echo ">> Signing record PASS: reinstalling the forger unit without --never-signed"
""" + reinstall_unit_script()


# ---------------------------------------------------------------- setup

class ForgerSetup(setup.Setup):
    """p: the relay setup fields (host, port, admin_user, admin_password, admin_key, user, user_password,
    key, harden) for the forger VPS, plus:
      relay: saved relay profile (host, port, user, key), relay_sudo: the relay user's password (WireGuard),
      link: 'wireguard' or 'public', address: validator tice1... address,
      consensus_key: local path of the wallet's <name>-consensus.key, key_pass: its passphrase,
      node_key: optional local path of the wallet's <name>-node.key for the relay.
    """

    def __init__(self, p, log, state, ask_trust):
        super().__init__(p, log, state, ask_trust)
        self.relay_node = None
        self.wg = p.get("link", "wireguard") == "wireguard"
        self.steps = [
            ("connect_root", "Connect as admin", self.s_connect_root),
            ("check", "Check the server", self.s_check_forger),
            ("update", "Update Ubuntu (no prompts)", self.s_update_forger),
            ("user", "Create user, SSH key, linger", self.s_user),
            ("firewall", "Firewall: SSH only, no open ports", self.s_firewall_forger),
            ("reboot", "Reboot and reconnect as user", self.s_reboot),
            ("download", "Download and verify release", self.s_download),
            ("install", "Install heartwood", self.s_install),
            ("config", "Config and join bundle", self.s_config_forger),
            ("relay", "Check the relay, read its node ID", self.s_relay),
        ]
        if self.wg:
            self.steps.append(("wireguard", "Private link (WireGuard)", self.s_wireguard))
        if p.get("node_key"):
            self.steps.append(("nodekey", "Relay: registered node key", self.s_relay_node_key))
        self.steps += [
            ("remote", "Relay: allow the forger (remoteAccess)", self.s_remote_access),
            ("keys", "Copy consensus key and passphrase", self.s_keys),
            ("validators", "config forger, check the key on chain", self.s_validators),
            ("relays", "Forger: point at the relay", self.s_relays),
            ("service", "Forger service (--never-signed if new)", self.s_service_forger),
            ("verify", "Verify the forger and its link", self.s_verify_forger),
        ]
        if p.get("harden"):
            self.steps.append(("harden", "Harden SSH (key login only)", self.s_harden))
        self.steps.append(("cleanup", "Clean up", self.s_cleanup))

    # ------------------------------------------------------------ checks
    def validate(self):
        super().validate()
        p = self.p
        r = p.get("relay") or {}
        if not r.get("host"):
            raise setup.SetupError("Pick the relay this forger will use (set it up first under Relay node).")
        if r.get("host") == p.get("host"):
            raise setup.SetupError("The forger needs its own VPS, not the relay's.")
        if not ADDR_RE.match(p.get("address", "")):
            raise setup.SetupError("Validator address: the tice1... account address from the Desktop Wallet.")
        for k, what in (("consensus_key", "consensus key"), ("node_key", "node key")):
            path = p.get(k)
            if k == "node_key" and not path:
                continue
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            if not KEYFILE_RE.match(name):
                raise setup.SetupError(f"The {what} file must be a .key file saved by the Desktop Wallet.")
        if not p.get("key_pass"):
            raise setup.SetupError("Fill in the passphrase of the wallet's key files.")
        if self.wg and not p.get("relay_sudo"):
            raise setup.SetupError("The WireGuard link needs the relay user's password (for sudo on the relay).")

    def _relay(self):
        if not (self.relay_node and self.relay_node.alive()):
            r = self.p["relay"]
            self.relay_node = ops.Node(r["host"], r["port"], r["user"], r.get("key") or self.p["key"]).connect()
        return self.relay_node

    def _relay_sudo(self, inner, what):
        script = ops.with_password(ops.sudo_script(
            "sudo -H bash -s <<'__RROOT__'\n" + ops.EXTRA_PRE + inner + "\n__RROOT__\n"), self.p["relay_sudo"])
        return self._run(self._relay(), script, what)

    @staticmethod
    def _remote_name(path):
        return path.replace("\\", "/").rsplit("/", 1)[-1]

    # ------------------------------------------------------------ base steps (forger flavour)
    def s_check_forger(self):
        out = self._rootrun(r"""
. /etc/os-release
echo "os=$PRETTY_NAME"; echo "ver=$VERSION_ID"; echo "arch=$(uname -m)"; echo "cpu=$(nproc)"
echo "ram=$(awk '/MemTotal/ {printf "%.1f", $2/1048576}' /proc/meminfo)"
echo "disk=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
""", "Server check")
        d = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
        if d.get("arch") != "x86_64":
            raise setup.SetupError(f"heartwood needs an x86-64 server, this one is {d.get('arch')}.")
        if d.get("ver") != "24.04":
            raise setup.SetupError(f"This setup is written for Ubuntu 24.04, the server runs {d.get('os')}.")
        warn = []
        if int(d.get("cpu") or 0) < 2:
            warn.append(f"{d.get('cpu')} CPU (2 recommended for a forger)")
        if float(d.get("ram") or 0) < 1.8:
            warn.append(f"{d.get('ram')} GB RAM (2 recommended)")
        if int(d.get("disk") or 0) < 15:
            warn.append(f"{d.get('disk')} GB free disk (20 recommended)")
        for w in warn:
            self.log(f"   [WARN] {w}")
        self.log("   server fits a forger (2 vCPU, 2 GB, 20 GB)" if not warn else "   continuing with the warnings above")

    def s_update_forger(self):
        self.s_update()
        if self.wg:
            self._rootrun("export DEBIAN_FRONTEND=noninteractive; apt-get -y install wireguard-tools >/dev/null "
                          "&& echo '   wireguard-tools installed'", "WireGuard install")

    def s_firewall_forger(self):
        port = int(self.p["port"])
        extra = f"ufw allow {port}/tcp\n" if port != 22 else ""
        self._rootrun(f"""set -e
ufw allow OpenSSH
{extra}ufw delete allow 17668/tcp >/dev/null 2>&1 || true
ufw default deny incoming
ufw default allow outgoing
ufw --force enable
ufw status
echo "   the forger opens no port: only SSH comes in" """, "Firewall")

    def s_config_forger(self):
        self._run(self._user(), f"""set -euo pipefail
C="{CONF}"
if [ -e "$C" ]; then echo "   config exists, kept"; else heartwood config publish --network testnet; fi
chmod 700 "$HOME/.config/heartwood" "$C"
install -d -m 700 "$C/crypto" "{DATA}" "{DATA}/forger"
tar -xzf ~/heartwood-dl/join-bundle.tar.gz -C "$C/crypto"
[ "$(tr -d ' \\n\\r\\t' < "$C/crypto/exceptions.json")" = "{{}}" ] || {{ echo "!! exceptions.json is not {{}}"; exit 3; }}
jq -e '.forger.plugins[] | select(.package=="heartwood-forger")' "$C/app.json" >/dev/null
echo "   configuration and join bundle in place (the forger keeps no chain and needs no peers)" """,
                  "Configuration")

    # ------------------------------------------------------------ relay side
    def s_relay(self):
        n = self._relay()
        rc, out = n.run(ops.STATUS)
        d = ops.parse_status(out)
        if d.get("active") != "active" or not d.get("api_ok"):
            raise setup.SetupError("The relay is not running or its API does not answer. Fix it on its page first.")
        if d.get("genesis_ok") is False or d.get("chain_ok") is False:
            raise setup.SetupError("The relay reports another genesis or chain ID.")
        if not d.get("synced"):
            raise setup.SetupError(f"The relay is still syncing (height {d.get('height')}). Retry once it is synced.")
        rv = ops.installed_version(d)
        fv = ops.parse_version(self._tag())
        self.result["relay_version"] = rv
        if rv and fv and ops.is_newer(fv, rv):
            raise setup.SetupError(f"The relay runs {rv}, older than {self._tag()}. Upgrade the relay first "
                                   "(its page > Upgrade), then Retry.")
        out = self._run(n, 'P="$HOME/heartwood-node.pass"; '
                           'echo "NODEID $(heartwood config node-key --network testnet --show-node-id '
                           '--passphrase-file "$P" | tail -1)"', "Reading the relay's node ID")
        m = re.search(r"NODEID\s+([0-9a-f]{64})", out)
        if not m:
            raise setup.SetupError("Could not read the relay's node ID.")
        self.result["relay_node_id"] = m.group(1)
        self.log(f"   relay synced at height {d.get('height')}, {rv}, node ID {m.group(1)[:16]}...")
        # the forger's public address as the relay will see it
        fip = self._run(self._user(), f"ip -4 route get {shlex.quote(self.p['relay']['host'])} 2>/dev/null "
                                      "| grep -oP 'src \\K[0-9.]+' | head -1", "Reading the forger's address").strip()
        if not re.fullmatch(r"[0-9.]{7,15}", fip or ""):
            fip = self.p["host"]
        self.result["forger_public_ip"] = fip.splitlines()[-1]

    def s_wireguard(self):
        rip, fip = self.p["relay"]["host"], self.result.get("forger_public_ip") or self.p["host"]
        if not re.fullmatch(r"[0-9.]{7,15}", rip):
            raise setup.SetupError("For WireGuard the relay must be saved by its IP address, not a host name.")
        out = self._relay_sudo(WG_KEYGEN, "WireGuard on the relay")
        rpub = re.search(r"WGPUB (\S+)", out).group(1)
        out = self._rootrun(WG_KEYGEN, "WireGuard on the forger")
        fpub = re.search(r"WGPUB (\S+)", out).group(1)
        key = f"/etc/wireguard/{WG_IF}.key"
        self._relay_sudo(wg_up_script(
            wg_conf(WG_RELAY_IP, key, fpub, WG_FORGER_IP, listen=True),
            f"ufw allow from {fip} to any port {WG_PORT} proto udp >/dev/null\n"
            f"ufw allow in on {WG_IF} to any port {P2P_PORT} proto tcp >/dev/null"), "Relay tunnel")
        self._rootrun(wg_up_script(wg_conf(WG_FORGER_IP, key, rpub, WG_RELAY_IP, endpoint=rip)), "Forger tunnel")
        out = self._run(self._user(), f"for i in 1 2 3 4 5 6; do ping -c1 -W2 {WG_RELAY_IP} >/dev/null 2>&1 && "
                                      f"{{ echo TUNNEL-UP; exit 0; }}; sleep 2; done; exit 1", "Tunnel check")
        if "TUNNEL-UP" not in out:
            raise setup.SetupError(f"The tunnel does not answer. Check that UDP {WG_PORT} reaches the relay "
                                   "(provider firewall), then Retry.")
        self.log(f"   tunnel up: relay {WG_RELAY_IP} <-> forger {WG_FORGER_IP} (UDP {WG_PORT}, only from {fip})")

    def s_relay_node_key(self):
        """Copy the wallet's registered node key to the relay and use it (the guide's step 5, relay side)."""
        n = self._relay()
        name = self._remote_name(self.p["node_key"])
        home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
        conf = f"{home}/.config/heartwood/testnet"
        have = n.run(f"[ -f {shlex.quote(conf + '/' + name)} ] && echo HAVE", env_pre=False)[1]
        if "HAVE" not in have:
            n.put_file(self.p["node_key"], f"{conf}/{name}", 0o600)
            self.log(f"   copied {name} to the relay")
        else:
            self.log(f"   {name} already on the relay, kept")
        out = self._run(n, setup.here_doc("KP", self.p["key_pass"]) + f"""set -euo pipefail
C="$HOME/.config/heartwood/testnet"; cd "$C"
T=$(mktemp "$HOME/.hw-pass.XXXXXX"); printf '%s\\n' "$KP" > "$T"; chmod 600 "$T"; unset KP
heartwood key inspect --unlock {shlex.quote(name)} --passphrase-file "$T" >/dev/null || {{ rm -f "$T"; echo "!! The passphrase does not open {name}."; exit 3; }}
if [ "$(jq -r '.keystore // empty' node-key.json 2>/dev/null)" = {shlex.quote(name)} ]; then
  rm -f "$T"; echo "   the relay already uses {name}"
  echo "NODEID $(heartwood config node-key --network testnet --show-node-id --passphrase-file "$HOME/heartwood-node.pass" | tail -1)"; exit 0
fi
[ -f "$HOME/heartwood-node.pass.pre-validator" ] || cp -p "$HOME/heartwood-node.pass" "$HOME/heartwood-node.pass.pre-validator"
heartwood stop relay --network testnet || systemctl --user stop $UNIT
heartwood config node-key --network testnet --keystore {shlex.quote(name)} --force
mv "$T" "$HOME/heartwood-node.pass"
heartwood start relay --network testnet || systemctl --user start $UNIT
echo "NODEID $(heartwood config node-key --network testnet --show-node-id --passphrase-file "$HOME/heartwood-node.pass" | tail -1)"
echo "   the relay now presents the registered node key (old passphrase kept as ~/heartwood-node.pass.pre-validator)"
""", "Registered node key")
        m = re.search(r"NODEID\s+([0-9a-f]{64})", out)
        if not m:
            raise setup.SetupError("Could not read the relay's new node ID.")
        self.result["relay_node_id"] = m.group(1)
        self.log(f"   relay node ID {m.group(1)}: check it matches the node key in the wallet's review")

    def s_remote_access(self):
        ip = WG_FORGER_IP if self.wg else (self.result.get("forger_public_ip") or self.p["host"])
        if not re.fullmatch(r"[0-9.]{7,15}", ip):
            raise setup.SetupError("remoteAccess takes a plain IP address: save the forger by its IP.")
        prog = remote_access_jq(ip)
        out = self._run(self._relay(), f"""set -euo pipefail
A="$HOME/.config/heartwood/testnet/app.json"
if jq -e --arg ip {ip} '.relay.plugins[] | select(.package=="heartwood-p2p") | .options.remoteAccess // [] | index([$ip])' "$A" >/dev/null; then
  echo "   {ip} already in remoteAccess"; exit 0
fi
cp -p "$A" "$A.bak-$(date +%Y%m%d-%H%M%S)"
jq {shlex.quote(prog)} "$A" > "$A.new" && chmod 600 "$A.new" && mv "$A.new" "$A"
jq -c '.relay.plugins[] | select(.package=="heartwood-p2p") | .options.remoteAccess' "$A"
echo "CHANGED"
""", "remoteAccess")
        if "CHANGED" in out:
            self._run(self._relay(), "heartwood restart relay --network testnet || systemctl --user restart $UNIT; "
                                     "sleep 5; systemctl --user is-active $UNIT", "Relay restart")
            self.log(f"   relay restarted; it admits the forger from {ip}")
        if not self.wg:
            self.log(f"   the relay's P2P port {P2P_PORT} is public already; the forger connects to it")

    # ------------------------------------------------------------ forger side
    def s_keys(self):
        n = self._user()
        name = self._remote_name(self.p["consensus_key"])
        home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
        dst = f"{home}/.config/heartwood/testnet/{name}"
        if "HAVE" in n.run(f"[ -f {shlex.quote(dst)} ] && echo HAVE", env_pre=False)[1]:
            self.log(f"   {name} already on the forger, kept")
        else:
            n.put_file(self.p["consensus_key"], dst, 0o600)
            self.log(f"   copied {name} to the forger (mode 600)")
        self._run(n, setup.here_doc("KP", self.p["key_pass"]) + f"""set -euo pipefail
P="{PASS_FILE}"
if [ -f "$P" ]; then echo "   passphrase file exists, kept"; else (umask 077; printf '%s\\n' "$KP" > "$P"); echo "   passphrase file written (mode 600)"; fi
unset KP
cd "{CONF}"
heartwood key inspect --unlock {shlex.quote(name)} --passphrase-file "$P" | grep -iE 'key id|kind|type' || true
echo "   the passphrase opens {name}" """, "Consensus key")
        self.result["consensus_file"] = name

    def s_validators(self):
        n = self._user()
        name = self.result.get("consensus_file") or self._remote_name(self.p["consensus_key"])
        addr = self.p["address"]
        out = self._run(n, f"""set -euo pipefail
cd "{CONF}"
V=validators.json
if [ -f "$V" ] && [ "$(jq -r '.validators[0].address' "$V")" = {shlex.quote(addr)} ] \\
   && [ "$(jq -r '.validators[0].consensus.keystore' "$V")" = {shlex.quote(name)} ]; then
  echo "   validators.json already names this validator and key"
else
  heartwood config forger --network testnet --address {shlex.quote(addr)} --consensus-keystore {shlex.quote(name)} --force
fi
chmod 600 "$V"
echo "KEYID $(jq -r '.validators[0].consensus.keyId' "$V")"
""", "config forger")
        m = re.search(r"KEYID\s+([0-9a-f]+)", out)
        kid = m.group(1) if m else ""
        self.result["key_id"] = kid
        # the key on chain (from the relay's API)
        _, lst = self._relay().run(ops.VALIDATOR_LIST, timeout=60)
        import node_watch as watch
        me = watch.find_validator(watch.parse_validator_list(lst), addr)
        if not me:
            self.result["registered"] = False
            self.log("   [WARN] the validator is not registered yet: register it in the Desktop Wallet. The forger "
                     "is set up and will start signing once it is registered and seated.")
            return
        self.result["registered"] = True
        chain = ((me.get("keys") or {}).get("consensus") or {}).get("key_id", "")
        pend = ((me.get("keys") or {}).get("pending_consensus") or {}).get("key_id", "")
        if kid and chain and kid != chain and kid != pend:
            raise setup.SetupError(f"The consensus key ({kid[:16]}...) is not the key registered on chain "
                                   f"({chain[:16]}...). Pick the <name>-consensus.key the wallet saved for "
                                   f"'{me.get('name')}'.")
        self.log(f"   key id matches the chain for '{me.get('name')}' (status {me.get('status')})")

    def s_relays(self):
        rid = self.result.get("relay_node_id")
        if not rid:
            self.s_relay()
            rid = self.result["relay_node_id"]
        addr = WG_RELAY_IP if self.wg else self.p["relay"]["host"]
        local = WG_FORGER_IP if self.wg else ""
        prog = relays_jq(addr, rid, local)
        self._run(self._user(), f"""set -euo pipefail
A="{CONF}/app.json"
[ -f "$A.orig" ] || cp -p "$A" "$A.orig"
jq {shlex.quote(prog)} "$A" > "$A.new" && chmod 600 "$A.new" && mv "$A.new" "$A"
jq -c '.forger.plugins[] | select(.package=="heartwood-forger") | .options' "$A"
echo "   the forger uses {addr}:{P2P_PORT} (node ID pinned)" """, "Forger relays")

    def s_service_forger(self):
        addr = self.p["address"]
        out = self._run(self._user(), f"""set -euo pipefail
U="$HOME/.config/systemd/user/{FORGER_UNIT}"
R="{RECORD_DIR}"
if ls "$R"/*.json >/dev/null 2>&1; then echo "RECORD yes"; else echo "RECORD no"; fi
[ -f "$U" ] && grep -q -- '--never-signed' "$U" && echo "FLAG yes" || echo "FLAG no"
heartwood version --verbose | sed -n 's/^release: *//p' | head -1 | sed 's/^/RELEASE /'
""", "Signing record check")
        has_record = "RECORD yes" in out
        rel = re.search(r"RELEASE\s+(\S+)", out)
        ver = ops.parse_version(rel.group(1)) if rel else None
        if has_record:
            self.log("   signing record found: the forger starts normally, without --never-signed")
            self._run(self._user(), reinstall_unit_script() if "FLAG yes" in out else self._install_unit(None),
                      "Forger service")
            self.result["never_signed"] = False
            return
        if ver and ops.is_newer(MIN_NEVER_SIGNED, ver):
            raise setup.SetupError(f"heartwood {ver} is older than {MIN_NEVER_SIGNED}, whose unit takes "
                                   "--never-signed. Upgrade, then Retry.")
        self.log("   no signing record: this validator signs for the first time, so the unit gets "
                 f"--never-signed {addr[:14]}...")
        self.log("   heartwood itself refuses it if the chain already holds a block of this validator; "
                 "then follow 'Signed before and lost the record' in the docs (never automated here).")
        self._run(self._user(), self._install_unit(addr), "Forger service")
        self.result["never_signed"] = True

    @staticmethod
    def _install_unit(address):
        ns = f" --never-signed {shlex.quote(address)}" if address else ""
        return f"""set -euo pipefail
U="$HOME/.config/systemd/user/{FORGER_UNIT}"
heartwood service install --role forger --network testnet --passphrase-file "{PASS_FILE}"{ns} --dry-run 2>&1 | grep -E 'ExecStart|WARN|warn' || true
heartwood service install --role forger --network testnet --passphrase-file "{PASS_FILE}"{ns}
grep -E '^ExecStart=' "$U"
systemctl --user daemon-reload
systemctl --user enable {FORGER_UNIT} >/dev/null 2>&1
heartwood start forger --network testnet || systemctl --user restart {FORGER_UNIT}
sleep 4
systemctl --user is-active {FORGER_UNIT}
"""

    def s_verify_forger(self):
        n = self._user()
        time.sleep(6)
        d = parse_forger_status(n.run(FORGER_STATUS)[1])
        if d.get("active") != "active":
            n.run(f"journalctl --user -u {FORGER_UNIT} -n 25 --no-pager -o cat", on_line=self.log)
            raise setup.SetupError("The forger service is not running; the log above shows why.")
        if d.get("link") == "down":
            raise setup.SetupError(f"The forger cannot reach its relay's P2P port {P2P_PORT}.")
        self.log(f"   forger active, relay link {d.get('link') or '?'}, {d.get('relays')}")
        st, text = signing_state(d)
        self.log(("   " if st in ("ok", "first") else "   [WARN] ") + text)
        if d.get("refuse"):
            self.log("   [WARN] last refusal: " + d["refuse"])
        n.run(FORGER_DOCTOR.format(addr=shlex.quote(self.p["address"])), on_line=self.log)
        self.result.update(version=ops.parse_version(d.get("version")))

    def s_cleanup(self):
        super().s_cleanup()
        if self.relay_node:
            self.relay_node.close()

    def report(self):
        r, p = self.result, self.p
        rel = p["relay"]
        return "\n".join([
            "IceRoot testnet forger - setup report",
            f"Date:          {r.get('finished', time.strftime('%Y-%m-%d %H:%M'))}",
            f"Forger:        {p['user']}@{p['host']}:{p['port']}",
            f"Relay:         {rel['user']}@{rel['host']}:{rel['port']}",
            f"Link:          {'WireGuard ' + WG_RELAY_IP + ' <-> ' + WG_FORGER_IP if self.wg else 'public addresses'}",
            f"Relay node ID: {r.get('relay_node_id', '')}",
            f"Validator:     {p['address']}",
            f"Key id:        {r.get('key_id', '')}",
            f"Release:       {self.tag or ''}",
            f"First start:   {'--never-signed (removed after the first block)' if r.get('never_signed') else 'normal'}",
            "Files:         ~/.config/heartwood/testnet/" + (r.get("consensus_file") or "<name>-consensus.key") +
            ", validators.json, ~/heartwood-forger.pass",
            "",
            "Rules: one consensus key on exactly one forger. Never restore or edit the signing record.",
            "Unofficial community tool by Zuizzi. Not affiliated with IceRoot.",
        ]) + "\n"


# ---------------------------------------------------------------- passwords and key passphrases
MIN_USER_PASSWORD = 8
MIN_KEY_PASSPHRASE = 8


def key_passphrase_script(role, new_pass):
    """Seal this host's key files under new_pass and swap the passphrase file the unit reads.

    forger: every keystore named in validators.json (enacted and pending), passphrase ~/heartwood-forger.pass.
    relay: the keystore named in node-key.json, passphrase ~/heartwood-node.pass; only when it is the
    registered node key (the forger setup put it there), since the tool's own node key has its own
    random passphrase. The running process keeps the key it opened, so nothing restarts: each file is
    opened again with the new passphrase before the old passphrase file is replaced, and the old key
    file is kept until then. Prints DONE, SKIP or fails with !!."""
    if role not in ("forger", "relay"):
        raise ValueError(role)
    pf = PASS_FILE if role == "forger" else RELAY_VPASS
    if role == "forger":
        names = ('jq -r \'.validators[] | (.consensus.keystore // empty), '
                 '(.pendingConsensus.keystore // empty)\' validators.json')
    else:
        names = "jq -r '.keystore // empty' node-key.json"
    guard = "" if role == "forger" else f"""
if [ ! -f "$HOME/heartwood-node.pass.pre-validator" ]; then
  echo "SKIP the relay uses the tool's own node key (random passphrase), not the wallet's; left as is"; exit 0
fi"""
    return setup.here_doc("NP", new_pass) + f"""set -euo pipefail
cd "{CONF}"
P="{pf}"
[ -f "$P" ] || {{ echo "!! $P is missing"; exit 3; }}{guard}
FILES=$({names} | sort -u)
[ -n "$FILES" ] || {{ echo "!! No key file named in the configuration"; exit 3; }}
N=$(mktemp "$HOME/.hw-newpass.XXXXXX"); chmod 600 "$N"; printf '%s\\n' "$NP" > "$N"; unset NP
trap 'rm -f "$N"' EXIT
STAMP=$(date +%Y%m%d-%H%M%S)
for K in $FILES; do
  case "$K" in */*|.*|"") echo "!! Unexpected key file name $K"; exit 3;; esac
  if heartwood key inspect --unlock "$K" --passphrase-file "$N" >/dev/null 2>&1; then
    echo "   $K already opens with the new passphrase"; continue
  fi
  ID0=$(heartwood key inspect --unlock "$K" --passphrase-file "$P" 2>/dev/null | grep -i '^key id' | head -1 | cut -d' ' -f3) \\
    || {{ echo "!! The current passphrase file does not open $K; nothing changed"; exit 3; }}
  cp -p "$K" ".$K.bak-$STAMP"
  heartwood key change-passphrase "$K" --passphrase-file "$P" --new-passphrase-file "$N"
  ID1=$(heartwood key inspect --unlock "$K" --passphrase-file "$N" | grep -i '^key id' | head -1 | cut -d' ' -f3) \\
    || {{ echo "!! $K does not open with the new passphrase; the old file is .$K.bak-$STAMP"; exit 3; }}
  [ "$ID0" = "$ID1" ] || {{ echo "!! Key id changed for $K; the old file is .$K.bak-$STAMP"; exit 3; }}
  rm -f ".$K.bak-$STAMP"
  echo "   $K resealed under the new passphrase (same key)"
done
cp "$N" "$P.new" && chmod 600 "$P.new" && mv "$P.new" "$P"
echo "   $P now holds the new passphrase; the running {role} keeps its key, the next start reads the new one"
echo "DONE"
"""


def user_password_script(user, new_password):
    """Change user's login and sudo password. Wrap with ops.with_password(script, current_password)."""
    if not setup.USER_RE.match(user or ""):
        raise ValueError("Unexpected user name")
    if len(new_password) < MIN_USER_PASSWORD:
        raise ValueError(f"The new password needs at least {MIN_USER_PASSWORD} characters.")
    return ops.sudo_script(setup.here_doc("NPW", new_password) + f"""set -e
printf '%s:%s\\n' {user} "$NPW" | sudo chpasswd
unset NPW
sudo -k
echo "   password changed for {user} (login and sudo)"
""")


# ---------------------------------------------------------------- blocks report (forger page)
BLOCK_EVENTS = r"""journalctl --user -u heartwood-testnet-forger.service --since "-__DAYS__ days" --no-pager -o short-iso \
 2>/dev/null | grep -E 'forged a new block|sends block .* again|will not sign|will not send its block|Forging failed|Broadcast block failed|is due to forge next' \
 | tail -n 2000"""

_FORGED = re.compile(r"forged a new block ([0-9a-f]{64}) at height (\d+)")
_RESENT = re.compile(r"sends block ([0-9a-f]{64}) at height (\d+) again")
_FAIL = re.compile(r"(Validator will not sign|Validator will not send its block|Forging failed|Broadcast block failed): (.*)")


def block_events_script(days=7):
    return BLOCK_EVENTS.replace("__DAYS__", str(int(days)))


def parse_block_events(out):
    """Journal lines -> list of {time, kind, height, id, reason}. kind: forged, resent, failed, due."""
    ev = []
    for ln in out.splitlines():
        t = ln.split(" ", 1)[0][:19].replace("T", " ")
        m = _FORGED.search(ln)
        if m:
            ev.append({"time": t, "kind": "forged", "id": m.group(1), "height": int(m.group(2))})
            continue
        m = _RESENT.search(ln)
        if m:
            ev.append({"time": t, "kind": "resent", "id": m.group(1), "height": int(m.group(2))})
            continue
        m = _FAIL.search(ln)
        if m:
            reason = re.sub(r"\s*:bangbang:\s*$", "", m.group(2)).strip()
            ev.append({"time": t, "kind": "failed", "what": m.group(1), "reason": reason[:160]})
            continue
        if "is due to forge next" in ln:
            ev.append({"time": t, "kind": "due"})
    return ev


def block_hashes_script(heights):
    """On the relay: print 'height hash' for each height from /block."""
    hs = " ".join(str(int(h)) for h in heights)
    return f"""for H in {hs}; do
  printf '%s ' "$H"
  curl -sS -m 10 -X POST http://127.0.0.1:17669/api/block -H 'content-type: application/json' \\
    -d '{{"network_identifier":{{"blockchain":"iceroot","network":"testnet"}},"block_identifier":{{"index":'"$H"'}}}}' \\
    | jq -r '.block.block_identifier.hash // ("error " + (.message // "?"))' 2>/dev/null || echo "error no answer"
done"""


ROUND_SCRIPT = ("curl -sS -m 10 -X POST http://127.0.0.1:17669/api/round/validators -H 'content-type: application/json' "
                "-d '{\"network_identifier\":{\"blockchain\":\"iceroot\",\"network\":\"testnet\"}}'")


def blocks_report(events, onchain, round_info, address):
    """Text lines for the output pane. onchain: height -> hash (or 'error ...'); round_info: /round/validators."""
    forged = [e for e in events if e["kind"] == "forged"]
    ok = [e for e in forged if onchain.get(e["height"]) == e["id"]]
    replaced = [e for e in forged if e["height"] in onchain and onchain[e["height"]] != e["id"]
                and not str(onchain[e["height"]]).startswith("error")]
    unknown = [e for e in forged if e not in ok and e not in replaced]
    failed = [e for e in events if e["kind"] == "failed"]
    resent = [e for e in events if e["kind"] == "resent"]
    lines = [f"   Forged {len(forged)} | on chain {len(ok)} | not on chain {len(replaced)}"
             + (f" | not checked {len(unknown)}" if unknown else "")
             + f" | resent {len(resent)} | refused or failed {len(failed)}"]
    reasons = {}
    for e in failed:
        key = f"{e['what']}: {re.sub(r'[0-9a-f]{16,}', '…', e['reason'])[:90]}"
        reasons[key] = reasons.get(key, 0) + 1
    for k, c in sorted(reasons.items(), key=lambda kv: -kv[1])[:6]:
        lines.append(f"   {c} x {k}")
    if round_info:
        me = next((v for v in round_info.get("validators") or [] if v.get("address") == address), None)
        r = round_info.get("round")
        if me:
            lines.append(f"   Round {r}: seated, rank {me.get('rank')}, forging position {me.get('forging_position')}, "
                         f"{me.get('blocks_produced', 0)} block(s) produced this round")
        else:
            lines.append(f"   Round {r}: not seated ({round_info.get('seats', '?')} seats), so no slot this round")
    recent = [e for e in events if e["kind"] in ("forged", "failed")][-12:]
    if recent:
        lines.append("   Latest:")
    for e in reversed(recent):
        if e["kind"] == "forged":
            st = ("on chain" if e in ok else "NOT on chain (another block at this height)" if e in replaced
                  else "not checked")
            lines.append(f"   {e['time']}  height {e['height']:,}  forged  {st}")
        else:
            lines.append(f"   {e['time']}  {e['what'].lower()}: {e['reason'][:80]}")
    return lines
