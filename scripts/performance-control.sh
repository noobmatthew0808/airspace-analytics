#!/usr/bin/env bash
# Root-owned allow-list: only the existing performance service and profiles.
set -euo pipefail
case "${1:-}" in
 silent)
  /usr/bin/powerprofilesctl set balanced
  /usr/bin/systemctl stop adsb-cpu-latency.service
  ;;
 maximum)
  /usr/bin/powerprofilesctl set performance
  /usr/bin/systemctl start adsb-cpu-latency.service
  ;;
 *) echo "Usage: airspace-performance-control {silent|maximum}" >&2; exit 2 ;;
esac
