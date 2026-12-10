# IceRoot Node Tool

> Unofficial community tool by Zuizzi. Not affiliated with or endorsed by IceRoot.
> Use at your own risk and check the official IceRoot documentation for changes.

A Windows control panel for an IceRoot heartwood **testnet relay** that was set up with the
IceRoot testnet node guide (systemd user service `heartwood-testnet-relay.service`).

## Start

1. Python 3.10 or newer must be installed (python.org, with "Add python.exe to PATH").
2. Double-click **Start IceRoot Node Tool.bat**. The first start creates a private `.venv`
   folder next to the tool and installs `paramiko`; later starts open the window directly.

## First use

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
| Connection | Open SSH terminal | Opens Windows Terminal (or cmd) logged in with the tool's key |
| Node | Refresh status | Relay state, sync height, peers, version, disk, RAM |
| | Health check | Runs `~/heartwood-health.sh` and shows the result |
| | Live logs | Streams the relay log until you press it again |
| | Restart relay | Restarts the service after confirmation |
| Upgrade | Check for upgrade | Compares the installed version with the newest testnet release on GitHub |
| | Upgrade to ... | Enabled only when a newer release exists (see below) |
| | Release notes | Opens the release page in the browser |
| Server | Update Ubuntu | `apt-get update` + `full-upgrade` with no prompts; keeps existing config files |
| | Reboot server | Reboots the VPS after confirmation |
| | Install health check | Copies the health check script to the VPS and adds the `health` alias |
| Backup | Download node key / passphrase | Saves each file separately to your PC |
| Danger zone | Reset database | Stops the relay, deletes the chain database, starts again. Needs you to type RESET |

**Update Ubuntu** and **Reboot server** need sudo. The tool asks for the password each time,
sends it inside the encrypted SSH session, and does not store it.

## How an upgrade works

1. Downloads the release archive, `SHA256SUMS`, its signature and the signing key into a temporary folder.
2. Refuses to continue unless the signing key fingerprint is
   `53D3 9696 212A C109 D478 F9E1 F97F 54EA DC7E A44B` (pinned in `node_ops.py`).
3. Checks the GPG signature and the SHA-256 checksum, and that the build reports `features: none`.
4. Stops the relay, optionally backs up the database (checkbox), keeps the old binary as
   `~/.local/bin/heartwood.prev`, installs the new one and starts the relay.
5. If the relay does not start, it puts the previous binary back and starts it again.

Nothing on the server changes until every check in steps 2 and 3 has passed.
Always read the release notes first: if a release needs extra steps, do those by hand.

## Files

| Where | What |
|---|---|
| `%APPDATA%\IceRootNodeTool\config.json` | Address, port, username, key path |
| `%APPDATA%\IceRootNodeTool\known_hosts` | Trusted server keys |
| `%USERPROFILE%\.ssh\iceroot_node_ed25519` | The tool's private SSH key (keep it private) |

The same key also works in Termius: import `iceroot_node_ed25519` as a key and attach it to the host.
