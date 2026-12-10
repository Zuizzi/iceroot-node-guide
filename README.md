# IceRoot testnet node guide

> Unofficial community project by Zuizzi. Not affiliated with or endorsed by IceRoot.
> Commands follow the [official IceRoot testnet documentation](https://docs.iceroot.com/network/run-a-testnet-node/)
> at the time of writing. Check it for changes before you run anything.

Run an IceRoot heartwood **testnet relay** on a fresh Ubuntu 24.04 VPS.

| | |
|---|---|
| **Web guide** | https://zuizzi.github.io/iceroot-node-guide/ (enter your username and VPS IP once, then copy each command in order) |
| **Windows tool** | https://zuizzi.github.io/iceroot-node-guide/tool/ ([installer](https://github.com/Zuizzi/iceroot-node-guide/releases/latest/download/IceRoot-Node-Tool-Setup.exe), Python included): **Set up new IceRoot Node** turns a fresh VPS into a verified relay; **Monitor IceRoot Node** shows status, alerts in the tray, history charts, verified upgrades and more. Everything runs on your own computer. |

## What the guide covers

1. Unattended Ubuntu update (no keyboard, charset or sshd_config prompts)
2. Non-root user, linger and firewall (only 17668/TCP open)
3. Download with GPG signature and SHA-256 verification
4. Configuration, join bundle, seed peers and node key
5. systemd user service that starts at boot
6. Chain check, key backup, reboot test
7. Health check script (`health`)
8. Maintenance: upgrades, database reset

## Repository

| Path | Contents |
|---|---|
| `index.html` | The web guide (single self-contained page) |
| `tool/` | Windows tool: source, [README](tool/README.md), [CHANGELOG](tool/CHANGELOG.md) and its web page (`tool/index.html`) |
| `.github/workflows/release-tool.yml` | When the tool's `VERSION` changes: builds the Windows program and installer on GitHub's Windows runner (self-tested), the portable zip and the Python zip, and publishes release `v<VERSION>` |

## Releasing a new tool version

1. Change `VERSION` in `tool/iceroot_node_tool.pyw`.
2. Add a `## <version>` section at the top of `tool/CHANGELOG.md`.
3. Commit and push. GitHub Actions builds the installer, the portable zip and the Python zip and publishes release `v<version>` (about 5 minutes).
