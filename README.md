# IceRoot testnet node guide

> Unofficial community project by Zuizzi. Not affiliated with or endorsed by IceRoot.
> Commands follow the [official IceRoot testnet documentation](https://docs.iceroot.com/network/run-a-testnet-node/)
> at the time of writing. Check it for changes before you run anything.

Run an IceRoot heartwood **testnet relay** and the **forger** of your validator, each on its own fresh Ubuntu 24.04 VPS.

| | |
|---|---|
| **Web guide** | https://zuizzi.github.io/slotwatch/ (enter your username and VPS IP once, then copy each command in order) |
| **Slotwatch for Windows** | https://zuizzi.github.io/slotwatch/tool/ ([installer](https://github.com/Zuizzi/slotwatch/releases/latest/download/IceRoot-Node-Tool-Setup.exe), Python included): sets up a relay and a forger: it turns fresh VPSs into a verified relay and its forger (WireGuard link, wallet key files copied, first block with `--never-signed` handled); then your slot, your nodes, your validator, rewards for your voters, alerts and verified upgrades. Everything runs on your own computer. |
| **Slotwatch for Android** | [IceRoot-Node-Tool.apk](https://github.com/Zuizzi/slotwatch/releases/latest/download/IceRoot-Node-Tool.apk) for Android 8 and later: the same screens on the phone. Settings move between both apps as one encrypted file ([more](android/README.md)) |
| **Live dashboard** | https://zuizzi.github.io/slotwatch/dashboard/ (Slotwatch: the current forging round, missed slots, finality, the race for the last seats, tROOT paid and burned, delegate tracking with alerts, and replay, straight from the public testnet API) |

## What the guide covers

Two tracks. **Relay node:**

1. Unattended Ubuntu update (no keyboard, charset or sshd_config prompts)
2. Non-root user, linger and firewall (only 17668/TCP open)
3. Download with GPG signature and SHA-256 verification
4. Configuration, join bundle, seed peers and node key
5. systemd user service that starts at boot
6. Chain check, key backup, reboot test
7. Health check script (`health`)
8. Maintenance: upgrades, database reset

**Forger node** (second VPS): SSH-only firewall, WireGuard tunnel to the relay, the wallet's key files,
`remoteAccess` and `relays`, `config forger`, first start with `--never-signed`, removing it after the first
block, and forger monitoring with the two-host upgrade order.

## Repository

| Path | Contents |
|---|---|
| `index.html` | The web guide (single self-contained page) |
| `tool/` | Slotwatch for Windows, and the code and screens of both apps: [README](tool/README.md), [CHANGELOG](tool/CHANGELOG.md) and its web page (`tool/index.html`) |
| `android/` | Android app: Kotlin and a web view around the code and screens in `tool/`, [README](android/README.md) |
| `signer/` | The payout wallet of the voter rewards: a small Rust program for the relay's server, [README](signer/README.md) |
| `dashboard/` | Slotwatch, the live testnet dashboard. Static files, no build step: `app.js` follows the chain and draws the rings, `more.js` adds the panels, replay, sound and alerts. Both apps show the same files as their Live screen (`?app`). Add `?demo` to the address for a simulated network; API addresses are in `CONFIG` in `app.js` |
| `.github/workflows/release-tool.yml` | When the tool's `VERSION` changes: builds the Windows program and installer on GitHub's Windows runner (self-tested), the portable zip, the Python zip and the signed Android app, and publishes release `v<VERSION>` |
| `.github/workflows/android.yml` | Builds and tests the Android app for every pull request: a real SSH server, then the whole app on an emulator |
| `.github/workflows/windows.yml` | Builds the Windows program and installer for every pull request that changes it, updates from the last release and uses the app on a real desktop |

## Releasing a new version

1. Change `VERSION` in `tool/iceroot_node_tool.pyw`.
2. Add a `## <version>` section at the top of `tool/CHANGELOG.md`.
3. Commit and push. GitHub Actions builds the installer, the portable zip and the Python zip and publishes release `v<version>` (about 5 minutes).
