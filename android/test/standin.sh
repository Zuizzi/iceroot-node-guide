#!/bin/bash
# Turns THIS ACCOUNT into a stand-in relay (SSH port 2299) and forger (2298) for tests. Only for a throwaway account:
# it puts fake systemctl, journalctl, heartwood and curl into ~/.local/bin. Prints the private key that logs in.
# The terminal test needs the account in the group tty (usermod -aG tty NAME), as its sshd does not run as root.
# Usage: test/standin.sh ADDRESS_OF_A_VALIDATOR
set -eu
HERE=$(cd "$(dirname "$0")" && pwd); D=$HOME/.standin; C=$HOME/.config/heartwood/testnet
R=$HOME/.local/share/heartwood/testnet/forger/signing-record-by-validator
rm -rf "$D"; mkdir -p "$D" "$C" "$R" "$HOME/.local/bin"; chmod 700 "$D"
install -m 755 "$HERE"/bin/* "$HOME/.local/bin/"
echo '{"forger":{"plugins":[{"package":"heartwood-forger","options":{"relays":[{"address":"127.0.0.1","port":17668}]}}]}}' > "$C/app.json"
echo "{\"validators\":[{\"address\":\"$1\",\"consensus\":{\"keyId\":\"aa\"}}]}" > "$C/validators.json"
echo '{}' > "$R/$1.json"; echo pass > "$HOME/heartwood-node.pass"; echo key > "$C/node.key"
install -m 755 "$HERE/../../tool/heartwood-health.sh" "$HOME/heartwood-health.sh"
ssh-keygen -q -t ed25519 -N '' -f "$D/id"; cp "$D/id.pub" "$D/authorized_keys"
for p in 2299 2298; do
  ssh-keygen -q -t ed25519 -N '' -f "$D/host$p"; chmod 600 "$D/host$p"
  printf '%s\n' "Port $p" "HostKey $D/host$p" "PidFile $D/pid$p" "AuthorizedKeysFile $D/authorized_keys" "StrictModes no" \
    "UsePAM no" "PasswordAuthentication no" "Subsystem sftp internal-sftp" > "$D/conf$p"
  "$(command -v sshd || echo /usr/sbin/sshd)" -f "$D/conf$p" -E "$D/sshd$p.log" || { cat "$D/sshd$p.log" >&2; exit 1; }
done
python3 -c "
import socket
s = socket.create_server(('127.0.0.1', 17668))
while True: s.accept()[0].close()" >/dev/null 2>&1 &
echo $! > "$D/pid17668"
cat "$D/id"
