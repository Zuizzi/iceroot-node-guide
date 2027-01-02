"""IceRoot Node Tool - the validator page without its window: sync proof, status, and the texts to copy."""
import json
import re
import socket
import time

import node_ops as ops
import node_watch as watch
from node_net import UNIT

STEPS = (("synced", "Relay synced and reachable (sync proof)"),
         ("applied", "Applied on Discord with address and sync proof"),
         ("funded", f"Registration {UNIT} received (about 250)"),
         ("registered", "Registered in the Desktop Wallet"),
         ("forger", "Forger online (attestation shown)"),
         ("proposal", "Proposal published on the validator portal"),
         ("contrib", "Contributions logged on the portal"),
         ("bound", "Mainnet address bound (when it opens)"))
VIEWS = ("Discord application", "Validator portal", "Forger setup commands", "Upgrade order", "Key rules",
         "Key backups")
TESTNET_OPEN = 1797012000   # 11 Dec 2026 18:00 UTC, public testnet
MAINNET_PLAN = 1801785600   # 5 Feb 2027 00:00 UTC, planned mainnet launch
PORTAL_URL = "https://validators.iceroot.com/my-validator"
DISCORD_URL = "https://discord.gg/aXBJrTGyZH"
LINKS = (("Discord", DISCORD_URL), ("Validator docs", "https://docs.iceroot.com/network/validators/"),
         ("Hardening", "https://docs.iceroot.com/validators/hardening/"), ("Portal", PORTAL_URL), ("Explorer", None))
SYNC_PROOF_CMD = ("curl -fsS -X POST http://127.0.0.1:17669/api/network/status "
                  "-H 'content-type: application/json' "
                  "-d '{\"network_identifier\":{\"blockchain\":\"iceroot\",\"network\":\"testnet\"}}'")


def clock_text(now):
    """Countdown to the public testnet, then to the planned mainnet launch."""
    def span(sec):
        d, rem = divmod(int(sec), 86400)
        h, m = rem // 3600, rem % 3600 // 60
        return f"{d} d {h} h" if d else f"{h} h {m} min"
    if now < TESTNET_OPEN:
        return f"Public testnet opens in {span(TESTNET_OPEN - now)}  (11 Dec 18:00 UTC)"
    elif now < MAINNET_PLAN:
        return f"Testnet live  |  mainnet planned for 5 Feb 2027, in {span(MAINNET_PLAN - now)}"
    else:
        return "Mainnet launch date reached: check the IceRoot announcements"


def explorer(name, address):
    """The validator page (by name), the account page (by address) or the testnet explorer."""
    name, address = (name or "").strip().lower(), (address or "").strip()
    page = f"validator/{name}" if name else f"account/{address}" if address else ""
    return f"https://scan.iceroot.com/{page}?net=testnet"


def watch_text(cur, count):
    """One line about the last check of the watched validator."""
    t = time.strftime("%H:%M")
    if not cur.get("registered"):
        return f"{t}: not registered yet ({count} validators on the network)."
    if cur.get("seated"):
        att = "forger attesting" if watch.attesting(cur) else "no current attestation"
        return f"{t}: '{cur.get('name')}' seated, rank {cur.get('rank')} (round {cur.get('round')}), {att}."
    return f"{t}: '{cur.get('name')}' registered, not seated (status {cur.get('status') or '-'})."


def sync_proof(n, node, port, log, here):
    """Run the official sync proof on relay n and check it. Returns (proof or None, node ID or None).
    here: what the P2P port is tried from, such as "this PC"."""
    rc, out = node.run(SYNC_PROOF_CMD)
    raw = out.strip().splitlines()[-1] if out.strip() else ""
    try:
        d = json.loads(raw)
    except ValueError:
        log(f"!! The node API did not answer with JSON (exit {rc}): {out[-300:]}")
        return None, None
    ss, meta = d.get("sync_status") or {}, d.get("metadata") or {}
    checks = [
        ("genesis hash matches", (d.get("genesis_block_identifier") or {}).get("hash") == ops.GENESIS),
        ("chain id 17668", meta.get("chain_id") == ops.CHAIN_ID),
        ("synced: true", ss.get("synced") is True),
        (f"current_index {ss.get('current_index')} >= target_index {ss.get('target_index')}",
         isinstance(ss.get("current_index"), int) and isinstance(ss.get("target_index"), int)
         and ss["current_index"] >= ss["target_index"]),
    ]
    try:
        socket.create_connection((n["host"], port), timeout=6).close()
        reach = True
    except OSError:
        reach = False
    checks.append((f"P2P port {port} reachable from {here}", reach))
    _rc, nid = node.run("heartwood config node-key --network testnet --show-node-id "
                        "--passphrase-file ~/heartwood-node.pass 2>/dev/null | tail -1")
    nid = nid.strip()
    for text_, ok in checks:
        log(("[ OK ] " if ok else "[FAIL] ") + text_)
    if re.fullmatch(r"[0-9a-f]{64}", nid):
        log(f"   node ID {nid}", "dim")
    else:
        nid = None
    ok = all(c[1] for c in checks)
    if not ok:
        log("!! Not valid yet. Fix the failing lines (wait for sync, open the P2P port), then check again.")
    return {"raw": raw, "time": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()),
            "version": meta.get("software_version") or "", "ok": ok}, nid


def status(node, addr, name, log):
    """Look the validator up in /validator/list and say what it shows. Returns the finished keys of STEPS."""
    rc, out = node.run(ops.VALIDATOR_LIST)
    items = watch.parse_validator_list(out)
    if items is None:
        last = (out.strip().splitlines() or [""])[-1][:300]
        log(f"!! No answer from /validator/list (exit {rc}). Is the relay running and synced? "
            + (f"Answer: {last}" if last else ""))
        return []
    log(f"   {len(items)} validators registered on the testnet", "dim")
    me = watch.find_validator(items, addr, name)
    if not me:
        log(f"   Your validator is not registered yet. After the team sends the registration {UNIT}, "
            "register it in the Desktop Wallet.", "warn")
        return []
    done, rk = ["registered"], me.get("ranking") or {}
    w = int(rk.get("vote_weight") or 0) / 1e18
    log(f"[ OK ] registered as '{me.get('name')}' at height {me.get('registration_height')}, status {me.get('status')}")
    log(f"   round {rk.get('round')}: {'SEATED, rank ' + str(rk.get('rank')) if rk.get('seated') else 'not seated'}"
        f", vote weight {w:,.2f} {UNIT} from {rk.get('voters', 0)} voters")
    keys = me.get("keys") or {}
    for k in ("consensus", "node"):
        if k in keys:
            log(f"   {k} key {keys[k].get('key_id', '')[:16]}... since height {keys[k].get('since_height')}", "dim")
    if me.get("attestation"):
        log(f"[ OK ] online: forger attested in round {me['attestation'].get('round')}")
        done.append("forger")
    else:
        log("   no attestation yet: the forger is not online (or not seated this round)", "warn")
    return done


def text(view, host, form, node_id, proof):
    """The text of one of VIEWS. form: address, name, p2p; host: the relay's address."""
    host = host or "<node public address>"
    addr = form.get("address") or "<validator account address tice1...>"
    name = form.get("name", "")
    port = form.get("p2p") or "17668"
    nid = node_id or "<relay node id>"
    if view == VIEWS[0]:
        p = proof
        shown = (f"Sync proof ({p['time']}):\n{p['raw']}" if p else
                 "Sync proof: press Check sync proof, it is filled in here.")
        out = (f"IceRoot public testnet - validator application\n\n"
               f"Validator account address: {addr}\n"
               + (f"Validator name: {name}\n" if name else "")
               + f"Node public address: {host}\nP2P port: {port}\n"
               + (f"Node software: heartwood {p['version']}\n" if p and p.get("version") else "")
               + f"\n{shown}\n")
    elif view == VIEWS[1]:
        nm = name or "<name>"
        out = (f"Validator portal: {PORTAL_URL}\n"
               "Sign in with the wallet that holds the validator account. The signing identity owns\n"
               "the profile; it shows as a Candidate until the on-chain registration is verified.\n"
               "The portal does not apply for or reserve a seat: applications go through Discord.\n\n"
               "PROFILE (My validator)\n"
               f"- Name: {nm}  (use the same name as the on-chain registration)\n"
               "- Tagline and short description (160 characters, plain text)\n"
               "- Location or website (optional)\n"
               "- Proposal in Markdown: About, Operations, Contributions, Reward policy\n"
               "- Reward fields: sharing percentage, payout schedule, minimum payout\n"
               "  (leave empty when they do not apply; portal fields are not an on-chain declaration,\n"
               f"  that is SHARE_DECLARE with a 25 {UNIT} surcharge)\n\n"
               "CONTRIBUTIONS (My validator > Contributions > New contribution)\n"
               "- One entry per piece of work: title, summary (240 characters), category,\n"
               "  project link (optional), details in Markdown\n"
               "- Categories: development, infrastructure, community, education, tools,\n"
               "  security, ecosystem\n"
               "- Answer: what you did, who can use it and how, where the result is\n"
               "- Drafts stay private; publish the profile first, then the contributions\n"
               "- Report vulnerabilities through the private security form before publishing\n\n"
               "ON-CHAIN NAME (at registration in the Desktop Wallet)\n"
               "- 1 to 20 lowercase letters a-z; no iceroot, heartwood, reserved or banned words\n"
               f"- A validator's name never moves; included in the registration (about 250 {UNIT})\n"
               f"- Do not register a name separately first (NAME_REGISTER adds 125 {UNIT})\n")
    elif view == VIEWS[2]:
        out = (f"# Forger setup by hand (public testnet). The tool does all of this for you:\n"
               f"# start screen > Set up a forger node. Steps follow docs.iceroot.com/validators/start/.\n"
               f"# The consensus key lives only on the forger host, on exactly one forger.\n\n"
               f"# 1. Forger VPS: the relay guide's steps 1-4 only (user, firewall, verified download,\n"
               f"#    join bundle). No open port: the forger has no listener.\n\n"
               f"# 2. Copy the wallet's <name>-consensus.key to the forger (scp), then on the forger:\n"
               f"cd ~/.config/heartwood/testnet && chmod 600 <name>-consensus.key\n"
               f"heartwood key inspect --unlock <name>-consensus.key\n"
               f"heartwood config forger --network testnet --address {addr} --consensus-keystore <name>-consensus.key\n"
               f"# check: validators.json keyId = keys.consensus.key_id in /validator/list\n\n"
               f"# 3. Relay app.json, relay profile, heartwood-p2p: forger's plain IP in remoteAccess\n"
               f"#    \"remoteAccess\": [\"127.0.0.1\", \"::ffff:127.0.0.1\", \"::1\", \"10.90.0.2\"]\n"
               f"#    then: heartwood restart relay --network testnet\n"
               f"# 4. Forger app.json, forger profile, heartwood-forger:\n"
               f"#    \"relays\": [{{\"address\": \"10.90.0.1\", \"port\": {port}, \"nodeId\": \"{nid}\"}}],\n"
               f"#    \"localAddress\": \"10.90.0.2\"      (WireGuard addresses; plain IPs, no host names)\n\n"
               f"# 5. First start of a validator that never signed (v0.1.0-testnet.5 and later):\n"
               f"heartwood service install --role forger --network testnet \\\n"
               f"  --passphrase-file \"$HOME/heartwood-forger.pass\" --never-signed {addr}\n"
               f"systemctl --user daemon-reload && systemctl --user enable --now heartwood-testnet-forger.service\n\n"
               f"# 6. After the first block, once this shows PASS with no warning:\n"
               f"heartwood doctor --network testnet --check forger.signing-record --validator {addr}\n"
               f"#    reinstall WITHOUT --never-signed and restart, well before the next slot:\n"
               f"heartwood service install --role forger --network testnet --passphrase-file \"$HOME/heartwood-forger.pass\"\n"
               f"systemctl --user daemon-reload && systemctl --user restart heartwood-testnet-forger.service\n"
               f"heartwood status forger --network testnet\n\n"
               f"# Warning 'the validator has no signing record' = step 5 was skipped. Never use\n"
               f"# --never-signed for a validator that signed before; never edit or restore the record.\n")
    elif view == VIEWS[3]:
        out = ("# Upgrade order for a validator (heartwood v0.1.0-testnet.3 and later)\n"
               "# Read the release announcement first: activation heights, store changes.\n"
               "heartwood update --check --network testnet          # is a newer release out?\n\n"
               "# Relay and forger on ONE host: one command, in the right order\n"
               "heartwood update --network testnet --restart-relay  # forger stopped first, relay synced, forger last\n\n"
               "# Relay and forger on TWO hosts\n"
               "heartwood stop forger --network testnet             # forger host: 1. forger first\n"
               "heartwood update --network testnet --restart-relay  # relay host:  2. new relay; wait until it is synced\n"
               "heartwood update --network testnet --no-restart     # forger host: 3. new binary\n"
               "heartwood start forger --network testnet            # forger host: 4. forger last\n\n"
               "# Run it in tmux: a window that closes during an update leaves the node stopped.\n"
               "# Not --restart: since v0.2.1 it also starts a stopped forger, such as an old one left on the\n"
               "# relay's server. Two forgers with one key are jailed.\n\n"
               "# When the announcement says the store changes: back up the database first\n"
               "heartwood stop all --network testnet\n"
               "cp -a ~/.local/share/heartwood/testnet/database ~/heartwood-db-backup\n"
               "heartwood update --network testnet --yes\n"
               "heartwood start all --network testnet --forger\n\n"
               "# Undo the last update: heartwood update --network testnet --rollback\n"
               "# Upgrading from testnet.2 or older: by hand once (Monitor > Upgrade does it).\n"
               "# Install releases before their activation height. Missed slots are not punished;\n"
               "# two forgers with one key are (jail + withheld rewards).\n")
    elif view == VIEWS[5]:
        out = ("Key backups - what to keep, where, and what never to restore\n\n"
               "VALIDATOR ACCOUNT (Desktop Wallet)\n"
               "- Recovery phrase on paper, kept offline in a safe place. It controls every account\n"
               "  derived from it; there is no reset and a theft is never reversed.\n"
               "- Optional: an encrypted wallet file (Save a wallet file) - still needs the password.\n"
               "- Type the phrase only into the wallet when restoring. Never into a website, chat,\n"
               "  form, this tool or a server.\n\n"
               "CONSENSUS KEY (forger host)\n"
               "- Keep an offline copy of the encrypted keystore file and its passphrase, separately.\n"
               "- It may run on exactly ONE forger. Never start a second forger from a backup while the\n"
               "  first one could still sign: two forgers with one key are jailed and lose rewards.\n"
               "- The signing record moves together with the key when you move hosts.\n"
               "  Never restore the signing record from a backup, never delete or edit it.\n"
               "- Lost or exposed: rotate with --next-consensus-keystore (see the validator docs).\n\n"
               "RELAY NODE KEY (relay host)\n"
               "- A backup is optional: a lost node key is replaced at once\n"
               "  (heartwood key new, heartwood config node-key --keystore <file>, restart the relay).\n"
               "- After a replacement the node ID changes: update the forger's relays entry.\n\n"
               "NO BACKUP NEEDED\n"
               "- Chain database and index: rebuilt by syncing. Never restore an old database copy\n"
               "  to fix a problem (only the documented upgrade rollback).\n\n"
               "STORE BACKUPS\n"
               "- Offline (USB stick or paper), at least two places, encrypted where possible.\n"
               "- Not in cloud drives, e-mail, chat or screenshots.\n")
    else:
        out = ("Key rules (from the IceRoot validator docs)\n\n"
               "- Account key: in the wallet only, never on a server. Consider a second key or multisig.\n"
               "- Consensus key: on exactly one forger. Never start a standby forger with the same key.\n"
               "- Node key: on the relay only (or the private relay behind sentries).\n"
               "- Signing record: moves with the consensus key. Never restore it from a backup,\n"
               "  never delete or edit it to get past a refusal.\n"
               "- Key files, validators.json and node-key.json readable only by the node's user.\n"
               "- One validator per operator: more than one loses the mainnet seat, no exception.\n"
               "- Node API (17669) and indexer (17670) never open to the internet.\n")
    return out
