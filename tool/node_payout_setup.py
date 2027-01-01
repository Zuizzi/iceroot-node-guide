"""IceRoot Node Tool - automatic voter rewards: installs node_payout.py on the relay's server, makes its wallet, and says in
words how the payouts are going. No GUI code; PayoutFlows is mixed into both apps like node_flows.Flows.

On the server: the program and payout-signer (signer/ in this repository) in /usr/local/lib/node-payout, the settings, the
sealed wallet and its passphrase in /etc/node-payout for root only, and what was paid in /var/lib/node-payout. systemd hands
the three root-only files to a locked-down service with a user of its own, every 5 minutes. The relay's user can read only
status.json, which holds no secrets. The wallet is a separate one: the validator's own key is never needed here.
"""
import hashlib
import json
import re
import shlex
import time

import node_ops as ops
import node_payout as payout
import node_watch as watch
from node_net import UNIT

DEFAULT = {"share": 25, "minute": 19 * 60, "limit": "200", "alert": payout.ALERT, "mode": "preview"}
MODES = {"preview": "Preview only: work it out, send nothing", "live": "Send the payouts", "off": "Paused"}
NO_VALIDATOR = "Your validator's address is not known yet. Open your forger's page once, or fill it in on the Validator page."
NOT_DECLARED = ("Sending stays off until your share is declared with this payout wallet's address. Save with Preview only first, then "
                "declare it in the Desktop Wallet, under Validator profile, and refresh this page.")
STAGE = ".cache/iceroot-node-tool/payout"
LIB = "/usr/local/lib/node-payout"

SERVICE = """[Unit]
Description=Voter rewards of an IceRoot validator
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=nodepayout
ExecStart=/usr/bin/python3 -I /usr/local/lib/node-payout/node_payout.py run
LoadCredential=config:/etc/node-payout/config.json
LoadCredential=wallet:/etc/node-payout/wallet.key
LoadCredential=secret:/etc/node-payout/secret
StateDirectory=node-payout
StateDirectoryMode=0755
TimeoutStartSec=30min
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes
SystemCallFilter=@system-service
"""

TIMER = """[Unit]
Description=Voter rewards of an IceRoot validator, every 5 minutes

[Timer]
OnCalendar=*:0/5
AccuracySec=10s

[Install]
WantedBy=timers.target
"""

# Runs as root. Uploaded files are copied out of the user's reach first and then compared with the app's own sums.
APPLY = r"""set -euo pipefail
export LC_ALL=C
umask 077
LIB=/usr/local/lib/node-payout; ETC=/etc/node-payout; VAR=/var/lib/node-payout; UNITS=/etc/systemd/system
[ "$(uname -m)" = x86_64 ] || { echo "!! The payout wallet needs a 64-bit Intel or AMD server."; exit 1; }
command -v python3 >/dev/null || { echo "!! python3 is missing on this server."; exit 1; }
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"; systemctl start node-payout.timer 2>/dev/null || true' EXIT
systemctl stop node-payout.timer node-payout.service 2>/dev/null || true
id nodepayout >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin nodepayout
install -d -m 755 "$LIB"
install -d -m 700 "$ETC"
install -d -o nodepayout -g nodepayout -m 755 "$VAR"
put() {  # name, sha256, mode
  cp -- "$FROM/$1" "$TMP/$1"
  echo "$2  $TMP/$1" | sha256sum -c --status || { echo "!! $1 did not arrive unchanged. Nothing was changed."; exit 1; }
  install -m "$3" "$TMP/$1" "$LIB/$1.new"
  mv "$LIB/$1.new" "$LIB/$1"
  echo "   installed $1"
}
@FILES@
if [ ! -s "$ETC/secret" ]; then
  [ ! -e "$ETC/wallet.key" ] || { echo "!! The passphrase of the payout wallet is missing."; exit 1; }
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$ETC/secret.new"
  mv "$ETC/secret.new" "$ETC/secret"
fi
if [ -e "$ETC/wallet.key" ]; then
  @KEEP@
else
  @MAKE@
fi
ADDRESS=$("$LIB/payout-signer" address "$ETC/wallet.key" "$ETC/secret" | sed -n 's/.*"address":"\([a-z0-9]*\)".*/\1/p')
[ -n "$ADDRESS" ] || { echo "!! The payout wallet does not open."; exit 1; }
cat > "$ETC/config.new" <<'__CONF__'
@CONF@
__CONF__
sed -i "s/@WALLET@/$ADDRESS/" "$ETC/config.new"
mv "$ETC/config.new" "$ETC/config.json"
cat > "$UNITS/node-payout.service" <<'__UNIT__'
@SERVICE@__UNIT__
cat > "$UNITS/node-payout.timer" <<'__UNIT__'
@TIMER@__UNIT__
chmod 644 "$UNITS/node-payout.service" "$UNITS/node-payout.timer"
systemctl daemon-reload
systemctl enable --now node-payout.timer 2>/dev/null
systemctl start --no-block node-payout.service
echo "   payout wallet: $ADDRESS"
echo "WALLET=$ADDRESS"
"""

PHRASE = ops.sudo_script(f"sudo {LIB}/payout-signer phrase /etc/node-payout/wallet.key /etc/node-payout/secret")
HAVE = f"sha256sum {LIB}/node_payout.py {LIB}/payout-signer 2>/dev/null; true"


def files():
    """{name on the server: content} of what runs there. The packaged apps carry the source as payout-engine."""
    source = ops.HERE / "payout-engine"
    engine = (source if source.exists() else ops.HERE / "node_payout.py").read_bytes().replace(b"\r\n", b"\n")
    signer = ops.HERE / "payout-signer"
    if not signer.exists():
        raise RuntimeError("payout-signer is missing. Use the released app, or build it first (signer/README.md).")
    return {"node_payout.py": engine, "payout-signer": signer.read_bytes()}


def conf_check(conf):
    """What is wrong with the settings, or ''. conf: validator, minute, limit and alert (text), mode."""
    if not re.fullmatch(r"tice1[a-z0-9]{20,90}", conf.get("validator") or ""):
        return NO_VALIDATOR
    good = lambda text: re.fullmatch(r"\d{1,9}(\.\d{1,6})?", text)  # noqa: E731
    if not good(conf["limit"]) or not float(conf["limit"]):
        return f"Write the daily limit as a number of {UNIT}, like 200."
    if not good(conf["alert"]):
        return f"Write the amount for the wallet alert as a number of {UNIT}, like 100. 0 turns it off."
    if conf["mode"] not in MODES:
        return "Unknown mode."
    if not payout.minute_ok(conf["minute"]):
        day = payout.local(payout.EPOCH % payout.DAY // 60)
        return (f"Choose another time. A reward day ends at {day} your time and has to be paid before {day} the next day, "
                f"so the two hours before {day} are too late.")
    return ""


def phrase_check(words):
    """A typed recovery phrase as one clean line. ValueError says what is wrong."""
    w = words.lower().split()
    if len(w) not in (12, 15, 18, 21, 24) or not all(re.fullmatch(r"[a-z]+", x) for x in w):
        raise ValueError("A recovery phrase is 24 words (or 12), with spaces between them.")
    return " ".join(w)


def apply_script(conf, sums, home, phrase=None):
    """The root script, still without the sudo password. sums: {name: sha256} of the files that were uploaded."""
    lib = f'"{LIB}/payout-signer"'
    if phrase:
        keep = 'echo "!! This server has a payout wallet already. Nothing was changed."; exit 1'
        make = f"{lib} import \"$ETC/wallet.key\" \"$ETC/secret\" > /dev/null <<'__WORDS__'\n{phrase_check(phrase)}\n__WORDS__"
    else:
        keep = 'echo "   the payout wallet stays as it is"'
        make = f'{lib} new "$ETC/wallet.key" "$ETC/secret" > /dev/null\n  echo "   new payout wallet made"'
    put = [f"FROM={shlex.quote(home + '/' + STAGE)}"] + [
        f"put {name} {sha} {'755' if name == 'payout-signer' else '644'}" for name, sha in sums.items()]
    text = json.dumps({"validator": conf["validator"], "wallet": "@WALLET@", "mode": conf["mode"], "minute": int(conf["minute"]),
                       "limit": conf["limit"], "alert": conf["alert"], "relay": "http://127.0.0.1:17669/api"})
    root = APPLY
    for k, v in (("@FILES@", "\n".join(put)), ("@KEEP@", keep), ("@MAKE@", make), ("@CONF@", text), ("@SERVICE@", SERVICE),
                 ("@TIMER@", TIMER)):
        root = root.replace(k, v)
    return ops.sudo_script(f"sudo bash <<'__ROOT__'\n{root}__ROOT__")


# ---------------------------------------------------------------- how it is going

def moment(ts, now):
    """Today 19:30, Tomorrow 19:30, or 3 Jan 19:30, in this device's time."""
    noon = time.mktime(time.localtime(now)[:3] + (12, 0, 0, 0, 0, -1))
    days = round((time.mktime(time.localtime(ts)[:3] + (12, 0, 0, 0, 0, -1)) - noon) / 86400)
    t = time.localtime(ts)
    day = {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get(days) or f"{t.tm_mday} {time.strftime('%b', t)}"
    return f"{day} {time.strftime('%H:%M', t)}"


STATE = {"due": ("not paid yet", "warn"), "sending": ("on its way", "warn"), "paid": ("paid", "ok"),
         "preview": ("preview, not sent", "mute"), "missed": ("missed", "brick")}


def view(s, now):
    """What the Voter rewards page shows: head, color, text, facts (as in node_flows), days [(when, amount, text, color)]."""
    blank = ("-", "", "ink", "mute")
    if not s:
        return {"head": "Not set up", "color": "mute", "facts": dict.fromkeys(("share", "balance", "next", "last"), blank), "days": [],
                "text": "Once a day, your voters can get their share of your rewards from a separate payout wallet on this relay. "
                        "Your PC or phone does not have to be on. Preview a payout first: it sends nothing."}
    t, low, mode = s.get("terms"), payout.low(s), s["mode"]
    bad = payout.problem(s, now) or (("low", low) if low else None)
    mine = bool(t) and t["wallet"] == s["wallet"]
    if bad:
        head, color, text = ("Running low" if bad[0] == "low" else "Needs you"), "warn" if bad[0] == "low" else "brick", bad[1]
    elif mode == "off":
        head, color, text = "Paused", "warn", "Nothing is worked out or sent. A reward day that is not paid within a day counts as missed."
    elif not t:
        head, color = "One step left: declare your share", "warn"
        text = ("In the IceRoot Desktop Wallet, open Validator profile and declare your share, every day, with the payout address "
                f"below. That costs 25 {UNIT}. Then send {UNIT} to the payout address. The first payout comes two to three days after the declaration.")
    elif s.get("sending"):
        head, color, text = "Paying your voters", "ok", "The payments are sent. This takes until they are final."
    elif s.get("reading"):
        head, color, text = "Working out the payout", "ok", "Reading what each voter should get. This takes some minutes."
    elif mode == "preview":
        head, color = "Preview only", "warn"
        text = "Each day is worked out but nothing is sent. When the figures look right, choose Send the payouts under Settings."
    else:
        head, color, text = "On", "ok", "Your voters are paid by themselves, every day."
    facts = dict.fromkeys(("share", "balance", "next", "last"), blank)
    if t:
        each = "every day" if t["days"] == 1 else f"every {t['days']} days"
        facts["share"] = (f"{t['share_bp'] / 100:g}%", each if t["from"] <= now else f"{each}, from {moment(t['from'], now)}", "ink",
                          "mute" if mine else "brick")
    else:
        facts["share"] = "-", "not declared yet", "ink", "mute"
    left = s.get("payouts_left")
    if s.get("balance") is not None:
        facts["balance"] = (payout.amount(int(s["balance"])), UNIT + (f", about {left:g} payouts" if left is not None else ""), "ink",
                            "brick" if low else "mute")
    if s.get("next") and mode != "off":
        facts["next"] = moment(s["next"], now), "preview, nothing is sent" if mode == "preview" else "payout starts", "ink", "mute"
    days = []
    for d in reversed(s.get("days") or []):
        word, col = STATE.get(d["state"], (d["state"], "mute"))
        days.append((moment(d["end"], now), payout.amount(int(d["total"])) + f" {UNIT}",
                     f"{d['voters']} voters, fees {payout.amount(int(d['fee']))} {UNIT}, {word}", col))
    if days:
        facts["last"] = days[0][1].split()[0], f"{UNIT}, {STATE.get(s['days'][-1]['state'], ('',))[0]}", "ink", days[0][3]
    return {"head": head, "color": color, "text": text, "facts": facts, "days": days}


PHRASE_TEXT = ("Write these words down on paper, in this order, and keep them safe. Whoever has them can spend what is in the "
               "payout wallet. You need them if the relay's server is lost. They are not stored in this app.\n\n"
               "Payout address:\n{address}\n\nRecovery phrase:\n{phrase}")


class PayoutFlows:
    """Mixed into both apps. Uses node_flows.Flows; _payout_done(address, phrase) runs in the window's thread."""
    pay_seen = {}       # {node name: (time, answer of payout.look)}

    def _payout_state(self, n):
        """The newest known payout status of a saved relay."""
        name = watch.node_name(n) if n else ""
        s = payout.status((self.node_last.get(name) or (0, None))[1] or self.node_old.get(name))
        return payout.newer(s, self.pay_seen.get(name))

    def _payout_look(self, n):
        """Ask the chain for the wallet and the declared share now. The relay itself looks every 5 minutes."""
        s = self._payout_state(n)
        if s:
            got = payout.look(payout.ask, s)
            self.pay_seen = {**self.pay_seen, watch.node_name(n): (time.time(), got)}

    def _payout_view(self, n):
        name = watch.node_name(n) if n else ""
        s = self._payout_state(n)
        v = view(s, time.time())
        if not s and not (self.node_last.get(name) or (0, None))[1]:
            v.update(head="", text="")      # not read yet
        return {**v, "wallet": s["wallet"] if s else "", "on": bool(s)}

    def _payout_share_form(self, n):
        """(title, text, fields) of the question before a preview. fields: dicts for a dialog, in order."""
        t = (self._payout_state(n) or {}).get("terms")
        return ("Preview a payout", "Works out what your voters would have got for the last finished reward day. Nothing is sent or changed.",
                [{"key": "share", "label": "Share for your voters, in %", "kind": "text",
                  "value": f"{t['share_bp'] / 100:g}" if t else str(DEFAULT["share"])}])

    def _payout_share(self, n, form):
        """(validator, share in basis points) from that form. ValueError says what is wrong."""
        s = self._payout_state(n)
        who = s["validator"] if s else self._my_address()
        if not who:
            raise ValueError(NO_VALIDATOR)
        m = re.fullmatch(r"(\d{1,3})(?:[.,](\d{1,2}))?\s*%?", form["share"].strip())
        bp = int(m[1]) * 100 + int((m[2] or "0").ljust(2, "0")) if m else 0
        if not 0 < bp <= 10000:
            raise ValueError("Write the share as a number from 0.01 to 100, like 25.")
        return who, bp

    def _payout_form(self, n):
        """(title, text, fields) of the settings."""
        s = self._payout_state(n)
        now = s or DEFAULT
        fields = [{"key": "mode", "label": "What it does", "kind": "select", "value": now["mode"], "options": list(MODES.items())},
                  {"key": "time", "label": "Time of the daily payout, in your time", "kind": "text", "value": payout.local(now["minute"])},
                  {"key": "limit", "label": f"Never send more than this for one day, in {UNIT}", "kind": "text", "value": now["limit"]},
                  {"key": "alert", "label": f"Tell me when the wallet holds less than this, in {UNIT} (0: never)", "kind": "text",
                   "value": now.get("alert", payout.ALERT)}]
        if not s:
            fields.append({"key": "phrase", "label": "Recovery phrase of a payout wallet you have (empty: make a new one)", "kind": "text",
                           "value": "", "optional": True})
        fields.append({"key": "password", "label": f"Password of {n['user']} on the relay, for sudo (not stored)", "kind": "secret"})
        end = payout.local(payout.EPOCH % payout.DAY // 60)
        return ("Voter reward settings" if s else "Set up voter rewards",
                ("" if s else "Installs the payout program on this relay and makes a separate payout wallet there. The key of your "
                 "validator is not needed and stays where it is. Start with the preview: nothing is sent.\n\n")
                + f"A reward day ends at {end} your time. In summer the payout is an hour later on your clock. The share is not set "
                "here: it is the one you declare in the Desktop Wallet."
                + ("" if self.cfg["alerts"].get("enabled") and n.get("watch") else
                   " Alerts are off for this relay, so a low wallet is only shown here. Turn them on to get a message."), fields)

    def _payout_conf(self, n, form):
        """(settings, recovery phrase or None, password) from that form. ValueError says what is wrong."""
        s = self._payout_state(n)
        conf = {"validator": s["validator"] if s else self._my_address(), "mode": form["mode"], "limit": form["limit"].strip().replace(",", "."),
                "alert": form["alert"].strip().replace(",", "."),
                "minute": payout.minute_of(form["time"])}
        bad = conf_check(conf)
        if bad:
            raise ValueError(bad)
        t = (s or {}).get("terms")
        if conf["mode"] == "live" and not (t and t["wallet"] == s["wallet"]):
            raise ValueError(NOT_DECLARED)
        words = form.get("phrase", "").strip()
        return conf, phrase_check(words) if words else None, form["password"]

    def _t_payout_preview(self, fields, validator, share_bp):
        e = payout.estimate(payout.ask, validator, share_bp, time.time(), lambda t: self.log("   " + t))
        for i, ln in enumerate(payout.estimate_text(e)):
            self.log(ln, None if i else "me")
        return e

    def _t_payout_apply(self, fields, password, conf, phrase=None):
        """Install or change the payouts on the relay. Safe to repeat; a wallet that exists stays."""
        bad = conf_check(conf)
        if bad:
            raise RuntimeError(bad)
        n = self._ensure_node(fields)
        before = payout.status(ops.parse_status(n.run(ops.STATUS, timeout=60)[1]))
        if before and before["validator"] != conf["validator"] and before.get("sending"):
            raise RuntimeError("A payout of the other validator is still on its way. Try again when it is final.")
        if conf["mode"] == "live":
            newest = payout.terms(payout.ask, conf["validator"])[1]
            if not before or not newest or newest["payout_address"] != before["wallet"]:
                raise RuntimeError(NOT_DECLARED)
        here = {name: (data, hashlib.sha256(data).hexdigest()) for name, data in files().items()}
        have = n.run(HAVE, timeout=30)[1]
        new = {name: v for name, v in here.items() if v[1] not in have}
        home = n.run('printf %s "$HOME"', env_pre=False)[1].strip()
        if new:
            self.log("   copying the payout program to the relay...")
            n.run(f'umask 077; mkdir -p "$HOME/{STAGE}"', env_pre=False)
            for name, (data, _sha) in new.items():
                n.put_bytes(f"{home}/{STAGE}/{name}", data)
        t0 = time.time()
        script = ops.with_password(apply_script(conf, {k: v[1] for k, v in new.items()}, home, phrase), password)
        rc, out = n.run(script, on_line=lambda ln: None if ln.startswith("WALLET=") else self.log(ln))
        n.run(f'rm -rf "$HOME/{STAGE}"', env_pre=False)
        if rc != 0:
            raise RuntimeError("Wrong sudo password. Nothing was changed." if rc == 9 else
                               "The payouts were not set up. The lines above say why.")
        wallet = re.search(r"^WALLET=(\w+)$", out, re.M).group(1)
        self.log("   waiting for the first look at your validator...")
        while time.time() - t0 < 60:
            time.sleep(3)
            s = payout.status(ops.parse_status(n.run(ops.STATUS, timeout=60)[1]))
            if s and s["mode"] == conf["mode"] and s["minute"] == conf["minute"] and s["limit"] == conf["limit"] and s.get("alert") == conf["alert"] \
                    and (not before or s["at"] != before["at"]):
                self.log(">> Saved on the relay. It looks every 5 minutes from now on.", "ok")
                break
        else:
            self.log("!! Saved, but the relay has not reported back yet. Press Refresh in a minute.", "warn")
        self._event(self._payout_name(fields), "ok", "Voter payouts set up" if not before else "Voter payout settings changed",
                    MODES[conf["mode"]].split(":")[0])
        self._t_status(fields)
        if not before:
            self.ui(self._payout_done, *((wallet, None) if phrase else self._payout_phrase(fields, password)))

    def _payout_name(self, fields):
        n = self._saved(fields)
        return watch.node_name(n) if n else f"{fields[2]}@{fields[0]}"

    def _t_payout_phrase(self, fields, password):
        self.ui(self._payout_done, *self._payout_phrase(fields, password))

    def _payout_phrase(self, fields, password):
        """(address, recovery phrase). Never goes through log()."""
        rc, out = self._ensure_node(fields).run(ops.with_password(PHRASE, password))
        try:
            got = json.loads(out.strip().splitlines()[-1])
            return got["address"], got["phrase"]
        except (ValueError, IndexError, KeyError):
            raise RuntimeError("Wrong sudo password." if rc == 9 else "The payout wallet could not be opened.") from None
