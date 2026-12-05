#!/usr/bin/env bash
# Root-owned allow-list; mirrors the user's proven delayed systemd restart command.
set -euo pipefail
case "${1:-}" in
 silent)
  DELAY="${2:-}"
  [[ "$DELAY" =~ ^[0-9]+$ ]] && (( DELAY >= 1 && DELAY <= 86400 )) || { echo "Invalid cooldown duration" >&2; exit 2; }
  UNIT="adsb-cpu-latency-restore"
  /usr/bin/systemctl stop "$UNIT.timer" >/dev/null 2>&1 || true
  /usr/bin/systemd-run --unit="$UNIT" --on-active="${DELAY}s" --timer-property=AccuracySec=1s /usr/bin/systemctl start adsb-cpu-latency.service
  /usr/bin/systemctl stop adsb-cpu-latency.service
  ;;
 maximum)
  /usr/bin/systemctl stop adsb-cpu-latency-restore.timer >/dev/null 2>&1 || true
  /usr/bin/systemctl start adsb-cpu-latency.service
  ;;
 *) echo "Usage: airspace-performance-control {silent SECONDS|maximum}" >&2; exit 2 ;;
esac
