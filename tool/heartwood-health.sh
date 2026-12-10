#!/usr/bin/env bash
# Heartwood testnet relay - health check
export PATH="$HOME/.local/bin:$PATH"
UNIT=heartwood-testnet-relay.service
GENESIS=355df584875be7a1f2d5c581afc3e6cb161e70fc9ea114922336139c16a9f454
FAILS=0
ok() { printf '%2s[ OK ] %s\n' '' "$*"; }
warn() { printf '%2s[WARN] %s\n' '' "$*"; }
bad() { printf '%2s[FAIL] %s\n' '' "$*"; FAILS=$((FAILS+1)); }
svc() { systemctl --user "$@" 2>/dev/null; }
logs() { journalctl --user -u "$UNIT" --no-pager "$@" 2>/dev/null; }

echo "=== Heartwood testnet relay health check - $(date '+%F %T %Z') ==="
echo; echo "Service"
if svc is-active --quiet "$UNIT"; then
  ok "relay running since $(svc show -p ActiveEnterTimestamp --value "$UNIT")"
else
  bad "relay service is NOT running"
fi
svc is-enabled --quiet "$UNIT" && ok "starts automatically at boot" \
  || bad "not enabled at boot"
LG=$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)
[ "$LG" = yes ] && ok "linger on (runs while logged out)" || bad "linger is off"
R=$(svc show -p NRestarts --value "$UNIT")
[ "${R:-0}" -gt 0 ] && warn "service auto-restarted $R time(s)" \
  || ok "no crash restarts"

echo; echo "Sync"
BODY='{"network_identifier": {"blockchain": "iceroot", "network": "testnet"}}'
J=$(curl -fsS -m 5 -X POST -H 'Content-Type: application/json' -d "$BODY" \
  http://127.0.0.1:17669/api/network/status 2>/dev/null)
if [ -z "$J" ]; then
  bad "node API on 127.0.0.1:17669 is not answering"
else
  G=$(jq -r '.genesis_block_identifier.hash // empty' <<<"$J")
  C=$(jq -r '.metadata.chain_id // empty' <<<"$J")
  S=$(jq -r '.sync_status.synced // empty' <<<"$J")
  H=$(jq -r '.sync_status.current_index // "?"' <<<"$J")
  T=$(jq -r '.sync_status.target_index // "?"' <<<"$J")
  [ "$G" = "$GENESIS" ] && ok "genesis hash matches" || bad "WRONG genesis: $G"
  [ "$C" = 17668 ] && ok "chain id 17668" || bad "WRONG chain id: $C"
  [ "$S" = true ] && ok "synced - height $H (target $T)" \
    || warn "still syncing - height $H of $T"
fi

echo; echo "Network"
PORTS=$(ss -Htln | awk '{print $4}')
grep -qE ':17668$' <<<"$PORTS" && ok "P2P port 17668 listening" \
  || bad "P2P port 17668 is not listening"
API=$(grep -E ':17669$' <<<"$PORTS")
if [ -z "$API" ]; then
  bad "API port 17669 is not listening"
elif grep -qvE '^(127\.0\.0\.1|\[::1\]):17669$' <<<"$API"; then
  bad "API 17669 is exposed beyond localhost: $API"
else
  ok "API port 17669 is localhost-only"
fi
P=$(logs --since "-10 min" | grep -oE '[0-9]+ of [0-9]+ peers on the network' | tail -1)
[ -n "$P" ] && ok "$P are responsive" || warn "no peer check logged in last 10 min"

echo; echo "System"
NTP=$(timedatectl show -p NTPSynchronized --value 2>/dev/null)
[ "$NTP" = yes ] && ok "clock synchronized" || bad "clock is NOT synchronized"
D=$(df --output=pcent "$HOME" | tail -1 | tr -dc '0-9')
[ "$D" -lt 85 ] && ok "disk ${D}% used" || bad "disk ${D}% used - free up space"
ok "memory $(free -h | awk '/^Mem:/ {print $3 " used of " $2}')"
ok "load $(cut -d' ' -f1-3 /proc/loadavg), $(uptime -p)"
E=$(logs --since "-1 hour" | grep -ciE 'error|panic|fatal')
[ "${E:-0}" -eq 0 ] && ok "no errors in the last hour of logs" \
  || warn "$E error line(s) in the last hour - see log lines below"

echo; echo "Relay status"
heartwood relay status --network testnet 2>&1 | awk '{printf "%2s%s\n", "", $0}'
echo; echo "Last 5 log lines"
logs -n 5 -o cat | cut -c1-150 | awk '{printf "%2s%s\n", "", $0}'
echo
if [ "$FAILS" -eq 0 ]; then echo "RESULT: healthy"
else echo "RESULT: $FAILS problem(s) found"; fi
