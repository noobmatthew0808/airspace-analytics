#!/usr/bin/env bash
# Root systemd path-unit worker; request file contents are strictly allow-listed.
set -euo pipefail
REQUEST="\${1:?request file required}"
RESULT="/run/airspace-performance-control/result.json"
MODE="$(sed -n '1p' "$REQUEST")"
DELAY="$(sed -n '2p' "$REQUEST")"
REQUEST_ID="$(sed -n '3p' "$REQUEST")"
if [[ ! "$REQUEST_ID" =~ ^[a-f0-9]{32}$ ]] || [[ "$MODE" != silent && "$MODE" != maximum ]] || [[ ! "$DELAY" =~ ^[0-9]+$ ]] || (( DELAY > 86400 )); then
  exit 2
fi
if /usr/local/sbin/airspace-performance-control "$MODE" "$DELAY" >/tmp/airspace-performance-control.log 2>&1; then
  printf '{"request_id":"%s","ok":true}\n' "$REQUEST_ID" > "$RESULT.tmp"
else
  MESSAGE="$(tail -c 220 /tmp/airspace-performance-control.log | tr '\n' ' ' | sed 's/"/\\\"/g')"
  printf '{"request_id":"%s","ok":false,"error":"%s"}\n' "$REQUEST_ID" "$MESSAGE" > "$RESULT.tmp"
fi
chmod 0644 "$RESULT.tmp"
mv -f "$RESULT.tmp" "$RESULT"
