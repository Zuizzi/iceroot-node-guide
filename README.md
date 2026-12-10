# IceRoot testnet node guide

> Unofficial community project by Zuizzi. Not affiliated with or endorsed by IceRoot.
> Commands follow the [official IceRoot testnet documentation](https://docs.iceroot.com/network/run-a-testnet-node/)
> at the time of writing. Check it for changes before you run anything.

Run an IceRoot heartwood **testnet relay** on a fresh Ubuntu 24.04 VPS.

| | |
|---|---|
| **Web guide** | https://zuizzi.github.io/iceroot-node-guide/ (enter your username and VPS IP once, then copy each command in order) |
| **PDF guide** | [IceRoot-Testnet-Node-Guide.pdf](IceRoot-Testnet-Node-Guide.pdf) |
| **Windows tool** | [IceRoot-Node-Tool.zip](https://github.com/Zuizzi/iceroot-node-guide/releases/latest/download/IceRoot-Node-Tool.zip) (**Set up new IceRoot Node**: fresh VPS to verified relay automatically; **Monitor IceRoot Node**: status, health check, logs, verified upgrades, Ubuntu updates, key backup, database reset) |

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
| `IceRoot-Testnet-Node-Guide.pdf` | The same guide as a PDF |
| `tool/` | Source of the Windows tool; see [tool/README.md](tool/README.md) |
