#!/bin/bash
# Starts a throwaway sshd on 127.0.0.1 for the SSH unit test and prints the SSH_TEST value for it.
# Usage: export SSH_TEST=$(test/sshd.sh /tmp/some-empty-folder 2299); kill "$(cat FOLDER/pid)" afterwards.
set -eu
D=$1; PORT=$2
mkdir -p "$D"; chmod 700 "$D"
[ -f "$D/host" ] || ssh-keygen -q -t ed25519 -N '' -f "$D/host"
[ -f "$D/id" ] || ssh-keygen -q -t ed25519 -N '' -f "$D/id"
cp "$D/id.pub" "$D/authorized_keys"
[ "$(id -u)" = 0 ] && mkdir -p /run/sshd
cat > "$D/conf" <<C
Port $PORT
ListenAddress 127.0.0.1
HostKey $D/host
PidFile $D/pid
AuthorizedKeysFile $D/authorized_keys
StrictModes no
PasswordAuthentication no
Subsystem sftp internal-sftp
C
"$(command -v sshd || echo /usr/sbin/sshd)" -f "$D/conf" -E "$D/log"
echo "$PORT,$(id -un),$D"
