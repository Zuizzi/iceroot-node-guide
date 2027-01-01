# IceRoot Node Tool

> Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.
> Use at your own risk and check the official IceRoot documentation for changes.

A Windows tool for an IceRoot heartwood **testnet relay** and its **forger**, each on its own VPS.
The start screen shows:

- the countdown to your validator's slot, on the running round of 53 slots
- your validators, one or more: seat, rank, vote margin, slot, missed slots, record, tROOT earned and the next seat check.
  Those of your forgers appear by themselves; **Track another validator** adds any other by name or address
- your relay and forger with their state; **Open relay** and **Open forger** lead to their pages
- **What happened**: the latest alerts, restarts, upgrades and missed slots

**Set up a node** starts the setup of a relay or a forger, or adds a node that already runs. **Validator** opens the
sync proof, the Discord application, seat and rank.
**Slotwatch** opens the [live dashboard](https://zuizzi.github.io/iceroot-node-guide/dashboard/) in a window of its own.

There is also an [Android app](../android/README.md) that does the same on a phone.

## Set up a forger node

You need a deployed, synced relay, a validator registered in the Desktop Wallet, the wallet's
`<name>-consensus.key` (and optionally `<name>-node.key`) with their passphrase, and a fresh
Ubuntu 24.04 VPS (2 vCPU, 2 GB, 20 GB).

| Step | What happens |
|---|---|
| Base steps | As for the relay (update, user, reboot, verified download, join bundle); the firewall lets only SSH in |
| Check the relay | Synced, same or newer release, reads its node ID |
| Private link | WireGuard on both hosts (relay 10.90.0.1, forger 10.90.0.2, UDP 51820 only from the forger); or public addresses |
| Registered node key (optional) | Copies `<name>-node.key` to the relay and switches the relay to it |
| remoteAccess | Adds the forger's address to the relay's `heartwood-p2p` entry and restarts the relay |
| Keys | Copies `<name>-consensus.key` to the forger (mode 600) and writes `~/heartwood-forger.pass` |
| config forger | Writes `validators.json` and checks the key id against `/validator/list` |
| relays | Points the forger's `heartwood-forger` entry at the relay (address, 17668, node ID) |
| Service | `service install --role forger`; with `--never-signed ADDRESS` when there is no signing record yet |
| Verify | Service active, relay link up, doctor's signing-record check |

After the first block, when `heartwood doctor --check forger.signing-record` passes, the tool reinstalls
the unit without `--never-signed` (automatically with alerts on, or **Remove --never-signed** on the forger page).
The wallet passphrase and the relay user's password are used during setup only and are not stored by the tool.

## Install

Download from the [tool page](https://zuizzi.github.io/iceroot-node-guide/tool/) or the latest
[release](https://github.com/Zuizzi/iceroot-node-guide/releases/latest):

| File | How |
|---|---|
| `IceRoot-Node-Tool-Setup.exe` | Recommended. Run it; Python is included, no administrator rights needed. Start menu shortcut, uninstall from Windows settings. |
| `IceRoot-Node-Tool-Portable.zip` | Unzip anywhere and run `IceRoot Node Tool.exe`. |
| `IceRoot-Node-Tool.zip` | Python version: needs Python 3.10+ (python.org, "Add python.exe to PATH"); run `Start IceRoot Node Tool.bat`, which prepares a private `.venv` and installs the packages. |

The program is not code-signed, so Windows may show **Windows protected your PC** the first time:
choose **More info > Run anyway**.

## Set up new IceRoot Node

You need a fresh Ubuntu 24.04 x86-64 VPS and the admin login from the provider.

1. Fill in the VPS address and SSH port, and the admin login:
   - **root** with its password on most providers;
   - a user such as **ubuntu** with sudo on AWS, Oracle and some others, with its password,
     or with the provider's key file (`.pem` or OpenSSH key) under **Admin key file**.
2. Choose a username and a password for the new user (for sudo and Termius logins).
3. Optional: **Key login only after setup** turns off SSH password logins. Termius then needs
   the tool's key (or use the provider's web console).
4. Press **Start setup**, confirm, and trust the server key fingerprint when asked.

The tool then runs these steps and ticks each one off:

| Step | What happens |
|---|---|
| Connect as admin, check the server | Ubuntu 24.04, x86-64; warns below 4 CPUs, 8 GB RAM, 200 GB free disk |
| Update Ubuntu | `full-upgrade` with no prompts, keeps existing config files; installs curl, jq, gnupg, chrony, ufw |
| Create user | User with sudo, the tool's SSH key, linger |
| Firewall | SSH and 17668/tcp only; the API port 17669 stays closed |
| Reboot | Reboots once, reconnects as the new user with the key, waits for clock sync |
| Download and verify | Newest testnet release; pinned signing key, GPG signature, SHA-256 of binary and join bundle |
| Install, configure | Binary (`features: none` check), config, join bundle (`exceptions.json` = `{}`), 3 seed peers |
| Node key | Creates the key and passphrase file; an existing key is never overwritten |
| Start relay | systemd user service with the passphrase file, starts at boot |
| Verify | Genesis hash and chain ID 17668 match, peers respond |
| Health check | Installs `~/heartwood-health.sh` and the `health` alias, runs it |
| Harden SSH (optional), clean up | Key-only SSH config checked with `sshd -t`; removes the download folder |

If a step fails, the cause is shown in the output. Fix it and press **Retry failed step**.
Every step is safe to repeat, so **Start setup** can also run again from the beginning.

When setup is done: **Save node key**, **Save passphrase** (to two different places),
**Save setup report** (node ID, key ID, versions) and **Open monitor**.

Passwords are used only while setup runs. They travel inside the encrypted SSH session,
are passed to the server without appearing in command lines or the output, and are not stored.

### Unfinished setup

If setup stops (app closed, PC restarted, tool updated), the form, the chosen key files, the step reached and
what earlier steps found are kept in `setup-draft.json` in the app folder. On the next start the tool offers to
continue from that step. Passwords and the key passphrase are kept only on Windows, sealed with DPAPI for your
Windows user; elsewhere you type them again. The file is removed when setup finishes.

## IceRoot Validator

For applying as a validator on the public testnet and running one afterwards:

- **Check sync proof** runs the official sync proof on your relay and checks what the team checks:
  genesis hash, chain ID 17668, `synced: true`, height not below its peers, and the P2P port reachable
  from outside. It also reads the relay's node ID.
- **Discord application**: the text to paste in the IceRoot Discord, filled with your validator account
  address, node address, P2P port and the sync proof output. **Copy** puts it on the clipboard.
- **Watch this validator**: alerts in the tray when the validator registers, gains or loses its seat, moves
  5 or more ranks, changes status, or the forger stops attesting. Runs with the background checks on the
  chosen relay (Alerts must be on); the last result is shown under the switch.
- **Key backups**: what to back up, where to keep it, and what never to restore.
- **Explorer** opens your validator page (by name) or account page (by address); the top bar counts down to
  the public testnet and then to the planned mainnet date.
- **Validator portal**: link to [My Validator](https://validators.iceroot.com/my-validator) and what the
  profile, contributions and on-chain name need (fields, limits, categories, name rules). **Open portal** opens it.
- **Doctor (onboarding)** runs `heartwood doctor --network testnet --profile onboarding`.
- **Validator status** looks up your validator in `/validator/list`: registration, seat, rank, vote weight
  and whether the forger is online.
- Other views to copy: **forger setup commands** (filled with your address and node ID), **upgrade order**,
  **key rules**.
- **Next steps** checklist, saved on your PC.

The validator account key always stays in the IceRoot Desktop Wallet; the tool never asks for it.

## Monitor: saved nodes, alerts, history

- **Saved nodes**: every node set up with the tool is saved. Pick one from the list to switch;
  **Save node** stores the current address, **Remove** forgets it (nothing changes on the server).
- **Alerts**: turn on background checks (every 2 to 60 minutes) for nodes with
  **Watch with alerts** ticked. Windows notifications appear when the relay stops, the server cannot be
  reached, the chain is wrong, no peers respond, the relay falls behind the network, the disk is almost
  full or a new heartwood release is out, and again when the problem is gone. With **Keep running in
  the tray**, closing the window keeps the checks going (green or red tray icon).
  Right-click the tray icon for the version, **Update to X** when one is out, **Open**, **Check nodes now**,
  **Check for updates** and **Exit**.
  **Start with Windows** starts the tool in the tray at login.
- **History**: every status check is recorded on your PC. The relay page shows the blocks behind the network and the
  responsive peers for 24 hours, 7 days or 30 days, and the share of checks in which the relay was up.
- **What happened**: the start screen lists the latest alerts, restarts, upgrades and missed slots.

Checks only run while the tool runs on your PC. The tool talks to your own servers over SSH, to GitHub to look for
new releases, and to the public testnet API (api-testnet.iceroot.com) for the slots and the voter rewards. That API sees your PC's
address and your validator address, which is public on the chain.

## Export and import settings

**Export / import** on the start screen moves your settings between PCs and phones as one file
(`iceroot-settings-<date>.iceroot`). The Windows tool and the Android app read each other's files.

- **In the file**: your nodes, the SSH keys that open them, the trusted server keys, the validator page and the alert rules.
- **Not in the file**: passwords, an unfinished setup, history, and what belongs to one device (alerts on or off, tray,
  start with Windows, theme).
- It is encrypted (AES-256-GCM, key from your password with scrypt). You choose the password at the export, at least 10
  characters, and need it for the import; it is not stored. **Whoever has the file and the password can log in to your
  servers**, so delete the file after the import. A file from **Export settings without SSH keys** opens nothing: the other
  device then needs **Set up key login** for each node.
- Before an import the tool shows what it would add and update. An import never removes a node and never replaces an SSH key
  or a trusted server key. A node you removed on one device has to be removed on the other one too.
- It is not a live sync: export again after you add or change a node.
- With alerts on in both apps, both check the nodes and both tell you.

## Slots: countdown and safe restarts

A round is 53 slots of 8 seconds, one for each seated validator, in an order that changes every round.

- The **start screen**, the **forger page** and the **Mini window** count down to your slot.
- **Safe to restart** means that your slot cannot come for at least 2 minutes. The order of the next round is not
  known in advance, so after your slot this is certain only until the round ends.
- **Restart after my slot** (or **Restart when it is safe**) waits for such a moment and for your block to be on the
  chain, then restarts. The upgrade of relay and forger can wait for 4 free minutes. An upgrade can take longer than
  that, so it may still miss a slot. The tool has to stay open while it waits.
- **Your slots, last 7 days** shows blocks made and slots missed per day.
- **Earned today / last 7 days / in total** adds up the payout recorded in each of your blocks since height 32,437, where
  rewards began: the block reward without the 10% for the network funds, plus your part of the fees. What you share with
  voters is not taken off. **Est.** marks an estimate: a day at your current rank, and sums while older blocks are still
  being read. These are tROOT without value.

## Voter rewards

The chain records which share of its rewards a validator declares, but it pays nobody: each validator has to send the share
itself. **Voter rewards** on the relay's page does that once a day, from the relay's server, in both apps.

1. **Preview a payout** shows the last finished reward day at any share: what you earned, what each voter would get, the fees.
2. **Set up** installs the payout program on the relay and makes a separate payout wallet there. Write down its recovery phrase.
   It starts as **Preview only**: every day is worked out, nothing is sent.
3. In the Desktop Wallet, under **Validator profile**, declare your share, every day, with the address of the payout wallet.
   A declaration costs 25 tROOT and counts from the first reward day that starts at least 24 hours later.
4. Send tROOT to the payout wallet. It holds only what you put there.
5. Under **Settings**, choose **Send the payouts**.

Good to know:

- A reward day ends at 18:00 UTC and has to be paid within the next one. The time you choose stays the same in UTC, so it
  moves by an hour on your clock between winter and summer.
- The amounts are the public indexer's own figures for each voter, and are paid only when they add up to its total for the day. Who
  voted for a part of the day gets that part.
- One transaction pays up to 256 voters and costs about 0.2 tROOT. The fees come on top of the share.
- **No double payments**: what the indexer has counted already is not paid again. A signed payment is stored before it is sent,
  and only the same payment is sent again until it is final.
- It stops and tells you (on the relay's page, and as an alert) when a day is above your limit, when the wallet cannot pay everybody,
  when the declared address is another one, or when a payout did not go out. It also tells you when the wallet holds
  less than the amount you set under Settings (100 tROOT at first).
- The key of your validator is never needed. The payout wallet's key is encrypted; the key and its passphrase are readable for
  root only and are handed to a service with its own user. Whoever gets root on the relay can take what is in the payout wallet, so keep
  only some days' worth there.
- If the server is lost: set up voter rewards on the new relay with the recovery phrase. Never run them on two servers at once.
- To remove it, send what is left to another address with the Desktop Wallet (import the recovery phrase), then on the relay:
  `sudo systemctl disable --now node-payout.timer && sudo rm -r /etc/systemd/system/node-payout.* /etc/node-payout /usr/local/lib/node-payout /var/lib/node-payout`

## Monitor: first use

After a setup the node page is ready to use. For a node set up by hand, choose **Set up a node > Add a node that
already runs**:

1. Fill in **VPS IP / host**, **Port** (22) and **Username** (the user that runs the node).
2. Press **Set up key login** and enter that user's password once.
   - The tool creates its own SSH key: `%USERPROFILE%\.ssh\iceroot_node_ed25519`
   - It adds the public key to `~/.ssh/authorized_keys` on the VPS.
   - The password is used for this one login and is not stored.
3. On the first connection the tool shows the server's key fingerprint. To be sure it is your
   VPS, compare it with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server.
   After you trust it, a changed server key is refused.
4. Press **Connect**. From now on the tool connects with the key, without a password.

## Buttons

| Group | Button | What it does |
|---|---|---|
| Page | SSH terminal | Opens Windows Terminal (or cmd) logged in with the tool's key |
| | Refresh | Relay state, sync height, peers, version, disk, RAM |
| | Health check | Runs `~/heartwood-health.sh` and shows the result |
| | Live logs | Streams the relay log until you press it again |
| | Restart after my slot / Restart when it is safe | Waits until your slot cannot come for at least 2 minutes, then restarts |
| | Restart now | Restarts the service after confirmation |
| Voter rewards | Preview a payout, Set up / Settings, Copy payout address, Recovery phrase | See [Voter rewards](#voter-rewards) |
| Upgrade | Check for upgrade | Compares the installed release (from `heartwood version --verbose`) with the newest testnet release on GitHub |
| | Upgrade to ... | Takes the place of Check for upgrade when a newer release exists (see below) |
| Server menu | Release notes | Opens the release page in the browser |
| | Update Ubuntu | `apt-get update` + `full-upgrade` with no prompts; keeps existing config files |
| | Reboot server | Reboots the VPS after confirmation |
| | Install health check | Copies the health check script to the VPS and adds the `health` alias |
| | Download node key / passphrase | Saves each file separately to your PC |
| Page | Reset database | Stops the relay, deletes the chain database, starts again. Needs you to type RESET |
| Server menu | Change user password | Changes the login and sudo password of the node user (at least 8 characters); asks for the current one |
| | Change key passphrase | Seals the validator key files under one new passphrase: the consensus key on the forger and the registered node key on the relay, and updates `~/heartwood-forger.pass` / `~/heartwood-node.pass`. Same keys, no restart; each file is reopened with the new passphrase before the old passphrase file is replaced. Also on the forger page |

**Update Ubuntu** and **Reboot server** need sudo. The tool asks for the password each time,
sends it inside the encrypted SSH session, and does not store it.

## How an upgrade works

A relay and the forger linked to it are always upgraded together, from either page: the forger stops, the relay is
upgraded and syncs, then the forger is upgraded and started. One that is already up to date is left as it is.

**heartwood v0.1.0-testnet.3 and later** update themselves. **Upgrade** runs
`heartwood update --network testnet --to <tag> --yes --restart-relay --sync-timeout 30m`, which:

1. Checks the release's ML-DSA-65 signature against the release keys built into heartwood, and the
   archive's SHA-256, before anything is stopped.
2. Stops a forger on the same server first, then the relay; swaps the binary (the old one is kept as
   `heartwood.prev`); starts the relay, waits for its sync, and starts the forger last.
3. Puts the previous binary back if the relay does not start.

It runs on its own on the server, so a lost connection does not stop it halfway: the tool connects again and follows
it. `--restart` is not used, because since v0.2.1 it also starts stopped forgers. An indexer on the same server is left
alone; coming from a release before v0.2.1, its index must be rebuilt ([official guide](https://docs.iceroot.com/network/upgrade-to-0-2-1/)).

With **Back up database** ticked, the tool stops everything (`heartwood stop all`), copies the database to
`~/heartwood-db-backup-<date>.tar.gz`, runs `heartwood update ... --no-restart`, and starts the relay again
(`heartwood start all --forger` when a forger was running). Undo: `heartwood update --network testnet --rollback`.

**testnet.2 and earlier** cannot update themselves, so the tool upgrades them by hand once:

1. Downloads the release archive, `SHA256SUMS`, its signature and the signing key into a temporary folder.
2. Refuses to continue unless the signing key fingerprint is
   `53D3 9696 212A C109 D478 F9E1 F97F 54EA DC7E A44B` (pinned in `node_ops.py`).
3. Checks the GPG signature, the SHA-256 checksum, `features: none` and the release stamp.
4. Stops the forger (if running) and the relay, optionally backs up the database, keeps the old binary as
   `~/.local/bin/heartwood.prev`, installs the new one and starts it with `heartwood start relay`
   (or `heartwood start all --forger`), so heartwood knows the units for later updates.
5. If the relay does not start, it puts the previous binary back and starts it again.

Always read the release announcement first: if a release needs extra steps, do those by hand.

## Files

| Where | What |
|---|---|
| `%APPDATA%\IceRootNodeTool\config.json` | Address, port, username, key path (no passwords) |
| `%APPDATA%\IceRootNodeTool\known_hosts` | Trusted server keys |
| `%APPDATA%\IceRootNodeTool\history\` | Status history per node (CSV, last 31 days) |
| `%APPDATA%\IceRootNodeTool\events.jsonl` | The list under What happened |
| `%APPDATA%\IceRootNodeTool\last.json`, `slot-days.json`, `rewards.json` | Last known state of each node, blocks per finished day and payouts of your blocks, for a quick start |
| `%USERPROFILE%\.ssh\iceroot_node_ed25519` | The tool's private SSH key (keep it private) |

The same key also works in Termius: import `iceroot_node_ed25519` as a key and attach it to the host.

**Updates:** the tool checks GitHub at start and every 3 hours. When a newer version is published, the start screen shows it with a **NEW** badge and the
footer shows a marker on every screen. In the installed version, **Update now** downloads the installer,
checks its SHA-256 against the release's `SHA256SUMS.txt`, installs it and reopens the tool; settings,
nodes, history and keys stay. The portable and Python versions open the download page.

Theme: **System**, **Light** or **Dark** in the footer of the window. System follows the Windows app theme.
