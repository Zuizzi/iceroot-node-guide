# Changelog

## 2.7.1

- Android: a version for Google Play. It is the same app with the same settings, but Google Play updates it. The APK from GitHub
  keeps its own updates.
- The privacy policy is under **Settings > About**.

## 2.7.0

- The app is now called **Slotwatch**, with a new design that is the same on Windows and Android. Each screen starts with the one
  thing you look for, and the rest stands in clear parts: Status, Blocks and Server for a forger, Earned, Seat and Voters for a
  validator. It installs over the old app and keeps your nodes and settings.
- Every question and every result comes in a panel, in plain words: what a restart means for your slot before, and how the node
  does after it. The log is one click away, and each node has its own.
- "Reboot needed" is gone. When Ubuntu wants a restart of the whole server, the node says so, with a button that can wait for a
  safe moment and tells you when the server is back.
- Faster: screens open at once with the last known figures, Live is read before you open it, and an open page stays fresh by itself.
- The addresses of your servers no longer show on the start screen, in titles or in notifications.
- Setting up a node goes page by page, with a last check before anything runs.
- Voter rewards: you get a message when the payout wallet holds less than an amount you choose, 100 tROOT at first. Change it under
  the payout settings; 0 turns it off. This replaces the fixed warning below three payouts.
- **Payout history** on the Voters page: a tab for each of the last 7 days with what each voter got, and the total paid to each voter
  since the start, with a search. It is read from the chain, so earlier payouts show too. **Last payout** shows the total that was sent.
- **Check again** on the Voters page reads the relay, the payout wallet and your declared share at once.
- Amounts on the testnet are called **tROOT** everywhere: in the apps, the messages and the live page.
- Windows: Live and the terminal open in the app's own window. The slot countdown is a small window that stays on top; turn it on
  under Settings. The app starts only once: opening it again brings its window back.
- Windows: the window uses Microsoft's WebView2, which is part of Windows 11 and comes with Edge on Windows 10. Without it, the same
  screens open in your browser.
- Mainnet is prepared: each node knows its network, and the app shows both. Mainnet cannot be chosen until a later version opens it.

## 2.6.0

- New: **Voter rewards** on the relay's page, in both apps. Once a day, at the time you choose, your voters get their share of
  your rewards from a separate payout wallet on the relay. Your PC or phone does not have to be on.
- **Preview a payout** shows what your voters would have got for the last reward day, and the network fees. It sends nothing.
- After the setup it works every day out without sending. You switch the sending on when the figures look right, and it needs your
  share declared in the Desktop Wallet with the address of the payout wallet.
- The share is always the one you declared. Nobody is paid twice, nothing above your daily limit is sent, and the apps tell
  you when the wallet runs low or a payout did not go out.

## 2.5.0

- The start screen shows your validators, one or more, as in the Android app: seat, rank, votes ahead of the first one without
  a seat, the slot of this round, missed slots, slots filled in 30 days, ROOT earned, and the next seat check. It says so when
  today's votes would cost a validator its seat, or win one.
- **Track another validator** adds any other one by name or address, also without a node in the tool. With several, the
  countdown shows whichever comes next, and the round marks the slots of all of them.
- **Slotwatch** opens the live dashboard in a window of its own, in the tool's theme and with your validators marked. **Open in
  Slotwatch** goes straight to one of them. It uses Microsoft Edge, or your browser when Edge is missing.
- The Android app is unchanged.

## 2.4.0

- Android: the start screen shows your validators, one or more: seat, rank, votes ahead of the first one without a seat, the
  slot of this round, missed slots, slots filled in 30 days, ROOT earned, and the next seat check. It says so when today's
  votes would cost a validator its seat, or win one.
- Android: the validators of your forgers are there by themselves. **Track another validator** adds any other one by name or
  address, also without a node in the app. With several, the countdown shows whichever comes next.
- Android: Slotwatch is a screen of the app: the live round, the seat race, all delegates, finality and the network. A touch
  on one of your validators opens its details there.
- Export / import carries the tracked validators along. The Windows tool is otherwise unchanged.

## 2.3.0

- New: IceRoot Node Tool for Android (8 or later). It does on the phone what this tool does on the PC: set up a relay or a
  forger, status, slot countdown, restarts and upgrades at a safe moment, logs, terminal, the validator page and alerts.
  Both apps run the same node code.
- New: **Export / import** on the start screen, in both apps. One encrypted file carries your nodes, their SSH keys and
  trusted server keys, the validator page and the alert rules to another PC or phone. An import adds and updates; it never
  removes a node and never replaces a key.
- Ready for heartwood v0.2.2-testnet.1. Checked against that release: setup and upgrade commands. It needs no index rebuild,
  so the note about an indexer no longer shows when you come from v0.2.1.

## 2.2.4

- Upgrade on a relay's page now upgrades the relay and its forger together, the same as on the forger's page. Before, it
  only offered to open the forger's page.
- When only one of the two is behind, both pages offer the upgrade. The one that is up to date is left as it is.
- After an upgrade the tool reads every node again and says plainly what happened: a success message with the old and new
  version of each node, or what failed and which node is still on the old release.
- "Check for upgrade" reads both nodes.
- When the relay's upgrade fails and the relay is running again, the forger is started again instead of staying stopped.

## 2.2.3

- Ready for heartwood v0.2.1-testnet.1. Checked against that release: setup, status, forger and upgrade commands.
- An upgrade no longer depends on your connection. It runs on its own on the server and the tool follows it; when the
  connection drops, the upgrade goes on and the tool connects again. Before, a lost connection in the middle could
  leave the relay stopped.
- The upgrade restarts the relay and a forger that is running, and nothing else (`--restart-relay`). Since v0.2.1,
  `heartwood update --restart` also starts stopped forgers, so an old forger left on the relay's server could have
  signed beside the real one.
- Before anything stops, the upgrade checks that the passphrase files are in place. It waits up to 30 minutes for the
  relay's sync, as the release advises.
- New alert "Heartwood upgrade needed": delegates announce a network upgrade that your relay does not know.
- "Forger refuses to sign" clears as soon as the relay accepts the forger again.

## 2.2.2

- After a relay restart the tool waits until the relay answers and is synced, and says how long that took. Before, it
  looked once after four seconds and could show a red "API does not answer" for a relay that was only starting.
- A relay that started less than three minutes ago is shown as starting, and sends no "Relay not answering" alert.
  One that crashed and was started again by the system still does.

## 2.2.1

- Fixed a false "Forger refuses to sign": a relay that did not answer for a moment ("Connection refused", for example
  while it restarts for an upgrade) counted as a refusal to sign for 30 minutes. Only real refusals count now, and a
  block made after one clears it.
- Log lines are shown without the colour codes of the terminal.

## 2.2.0

- **Earned ROOT**: the forger page shows what your validator earned today, in the last 7 days and in total, and the
  start screen shows today and the total. The sums come from the payout that the chain records in each of your blocks
  (block reward without the 10% for the network funds, plus your part of the fees), before anything you share with voters.
- A figure marked **Est.** is an estimate: the earnings of a day at your current rank, and sums whose older blocks are
  still being read. The first read takes about half a minute, later ones only fetch new blocks.

## 2.1.1

- Faster and smoother: a new screen is filled while it is hidden and shown when it is ready, without the parts appearing
  one after the other. The same goes for the theme, the connection panel and the output pane.
- The start screen updates only what changed. Its panels no longer blink with every check.
- Connections stay open while the tool runs: going back to a node needs no new login, and its last values are shown at
  once. Buttons stay usable while a status is being read.
- Nodes are checked at the same time, not one after the other, and the status script on the server runs its slow parts
  side by side.
- After a start, the last known values are shown until the first check has answered.
- Fixed: the countdown stood still while the window was maximized.

## 2.1.0

- New look for the start screen, the relay page and the forger page, in the colours of the Slotwatch dashboard, with
  the font Saira (bundled, not installed on your PC). Your nodes come first; setup is one button.
- **Your slot**: the start screen and the forger page count down to your validator's slot and show the running round
  of 53 slots: made, missed, forging now and still to come.
- **Restart after my slot**: when a restart could miss your slot, the tool offers to wait. It restarts once your block
  is on the chain and at least 2 minutes are free. **Upgrade relay + forger** can wait for 4 free minutes in the same
  way. Keep the tool open until then.
- **Your slots, last 7 days**: blocks made and slots missed per day, and your latest blocks.
- **Can it sign?** on the forger page: relay, link, service, signing record and seat, with the fix beside a failed line.
- **Mini window**: the countdown and the state of both nodes in a small window that stays on top.
- **What happened** on the start screen lists alerts, restarts, upgrades and missed slots.
- History is part of the relay page. The address fields are behind **Connection**, the output pane opens when it is
  needed, and server, backup and password actions are in one menu.
- When it opens, the tool reads every saved node once, also with Alerts off. It changes nothing on them.
- The slot data comes from the public testnet API (api-testnet.iceroot.com), which is asked for your validator address.

## 2.0.8

- Forger page: **Blocks (7 days)** counts the validator's forged blocks from the forger log, checks each against
  the chain on the relay (on chain or another block at that height), counts resends and refusals or failures by
  reason, lists the latest, and shows whether the validator has a slot in the current round.

## 2.0.7

- Validator page: Validator status, Sync proof and the other checks always run on a relay. After a forger page was
  opened, the page could keep the forger as its node, which has no API ("Failed to connect to 127.0.0.1 port 17669").

## 2.0.6

- Validator status, the forger setup's key check and validator alerts read `/validator/list` in pages of 100
  (the API's limit; a request for 1000 was refused with HTTP 400, shown as "exit 22"). On an error the tool
  shows the API's answer.

## 2.0.5

- Upgrade to v0.2.0-testnet.1 no longer rolls back: the testnet's `network.json` and `milestones.json` are built
  into every release, and an old copy from the join bundle in `crypto/` made the new release refuse to start
  ("milestones.json ... differs from the one built into this release"). Upgrade (relay page, and relay + forger)
  moves those copies aside as `*.pre-update` first and puts them back if the update fails.

## 2.0.4

- Setup remembers an unfinished deploy: form fields, chosen key files, the step reached and what earlier steps
  found. After the app is closed or updated it offers to continue from that step. Passwords and the key
  passphrase are kept only sealed with Windows DPAPI for your Windows user, and the file is removed when the
  setup finishes.
- Upgrade: when the relay does not stay up on the new release, the output shows its last log lines and
  service status (the reason heartwood rolled back).

## 2.0.3

- Key login only after setup never loosens root login: a server with `PermitRootLogin no` keeps it; only `yes`
  becomes key-only. Safe on a VPS that is already key-only.

## 2.0.2

- Relay and forger pages: **Passwords** group. **Change user password** changes the node user's login and
  sudo password. **Change key passphrase** seals the consensus key (forger) and the registered node key
  (relay) under one new passphrase and updates the passphrase files; the keys stay the same and nothing restarts.
- New user password: at least 8 characters (was 10).

## 2.0.1

- Forger setup: Browse opens the Desktop Wallet's key folder (`%USERPROFILE%\iceroot-validator-keys`), and the
  hint names it.

## 2.0

- Start screen: **Set up a relay node**, **Set up a forger node** and **Validator (optional)**, and a
  **Deployed** section with a card for every node (role, address, state). A card opens that node's own page.
- Node pages by role. The relay page is the former monitor. The forger page shows the service, signing record,
  relay link, validator and server, with Restart, Live logs, Doctor (signing record), Fix first start,
  Remove --never-signed and Upgrade relay + forger (forger stopped first, relay updated and synced, forger last).
- Forger setup on its own VPS: base steps with only SSH open, a WireGuard tunnel to the relay
  (10.90.0.1 / 10.90.0.2) or public addresses, the wallet's consensus key and passphrase copied to the forger,
  optionally the registered node key to the relay, the forger's address in the relay's `remoteAccess`,
  the relay's address, port and node ID in the forger's `relays`, `config forger` with the key id checked
  against the chain, and the systemd unit.
- First block: a validator with no signing record gets `--never-signed ADDRESS` in its unit (heartwood
  v0.1.0-testnet.5 and later). After the first signature, once the doctor passes the record, the tool reinstalls
  the unit without the flag, automatically with alerts on or with one button.
- Forger alerts: forger stopped, relay link down, no signing record (the forger will not sign), refusals in the
  log, disk.
- Relay upgrade on a relay that drives a forger on another host goes through the forger page, in the documented order.
- Validator: forger setup commands follow the current official steps (`service install --never-signed`).
- Setup falls back to v0.2.0-testnet.1 when GitHub cannot be reached.

## 1.9

- Upgrade uses `heartwood update` on heartwood v0.1.0-testnet.3 and later: release signature check,
  forger stopped first and started after the relay's sync, rollback if the relay does not start.
  With Back up database: stop all, database copy, update, start again.
- Upgrade by hand (testnet.2 and earlier): stops a running forger first, checks the release stamp,
  first start through `heartwood start`, so later updates know the units.
- Installed version read from the release stamp (`heartwood version --verbose`); binaries without one
  count as older than any testnet release.
- Status: forger service state.
- Setup: falls back to v0.1.0-testnet.3 when GitHub cannot be reached.
- Validator: Upgrade order view for `heartwood update` (one host, two hosts, store changes, rollback).

## 1.8

- Validator watch: tray alerts when the validator registers, gains or loses its seat, moves 5 or more ranks,
  changes status, or the forger stops attesting for two checks in a row (and when it recovers).
  Runs with the background checks on the relay picked on the Validator screen; last result shown under the switch.
- Validator: Explorer link opens the validator page (by name) or the account page (by address).
- Validator: countdown to the public testnet, then to the planned mainnet date.
- Validator: Key backups view (wallet recovery phrase, consensus key and signing record, relay node key,
  what not to restore, where to keep backups).
- What's new window: footer link, opens after an in-app update.

## 1.7.1

- Update check every 3 hours while the tool runs, and when the window is opened from the tray after an hour.
- Tray notification once per new version.

## 1.7

- Validator: new Validator portal view with the My Validator link, profile fields, contribution
  fields and categories, and on-chain name rules. Open portal button for this view.
- Validator: Portal link opens My Validator.

## 1.6.1

- Start screen: removed the duplicate disclaimer line above the footer.

## 1.6

- Tray menu: version line, Update to X (shown when a new version is out), Open, Check nodes now,
  Check for updates, Exit.
- Tray menu also opens on WM_CONTEXTMENU.

## 1.5

- Built-in updater for the installed version: Update now downloads the new installer from GitHub,
  checks it against the release's SHA256SUMS.txt, installs it silently and opens the new version.
  Settings, saved nodes, history and keys are kept.
- Update notice: NEW badge next to the button on the start screen, a marker in the footer on every
  screen, and a tray notification.
- Check for updates link on the start screen.
- Portable and Python versions open the download page instead.
- Releases include SHA256SUMS.txt for all downloads.

## 1.4

- IceRoot Validator section (third tile on the start screen): sync proof with the five checks the team
  makes (genesis, chain ID, synced, height against peers, P2P port reachable from outside), doctor with the
  onboarding profile, validator status lookup (registration, seat, rank, vote weight, attestation).
- Ready-to-copy Discord application filled with the account address, node address, P2P port and the sync
  proof; forger setup commands, upgrade order and key rules as copyable views.
- Next-steps checklist from relay to mainnet binding; steps tick themselves where the tool can check them.
- Theme switch recolours the window in place; connections, live logs and open windows stay as they are.

## 1.3

- Windows installer (IceRoot-Node-Tool-Setup.exe) with Python included: per-user install without
  administrator rights, Start menu shortcut, optional desktop shortcut, uninstall from Windows settings.
- Portable version (IceRoot-Node-Tool-Portable.zip): unzip and run, nothing to install.
- Program icon; navy tray icon.
- Start with Windows works for the installed program; uninstall removes it.
- Tool update notice opens the tool page.

## 1.2

- Background checks of saved nodes (every 2 to 60 minutes) with Windows notifications when the relay stops,
  the server is unreachable, the chain is wrong, there are no peers, the relay falls behind the network,
  the disk is almost full, or a new heartwood release is out; a second notification when it recovers.
- Tray icon (green or red), close to tray, start with Windows.
- Saved nodes: switch between servers in Monitor, watch each one with alerts.
- Status history per node with a chart (relay up/down, node and network height, responsive peers)
  for 24 hours, 7 days or 30 days.
- Setup works with a non-root admin login (for example ubuntu with sudo) and with a provider key file
  (.pem or OpenSSH key).
- Start file installs new packages automatically after an update.
- Light theme in Axiom style (light blue) and a dark theme; System follows the Windows setting.
- Links to iceroot.com, docs.iceroot.com, the official testnet node guide and the tool page.

## 1.1

- Start screen with Set up new IceRoot Node and Monitor IceRoot Node.
- Automatic setup of a fresh Ubuntu 24.04 VPS: update without prompts, user with SSH key and linger,
  firewall, reboot, verified download, configuration, node key, relay service, chain check, health check,
  optional key-only SSH. Every step is safe to repeat; an existing node key is never overwritten.
- Setup report, node key and passphrase download after setup.
- Notice on the start screen when a newer tool version is published.

## 1.0

- Monitor: status, health check, live logs, restart, verified upgrades with rollback, Ubuntu updates
  without prompts, reboot, node key and passphrase download, database reset.
- SSH key login set up from the tool; server key fingerprint check.
