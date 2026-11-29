#!/usr/bin/env bash
# Explicit one-time opt-in; website updates cannot modify the privileged helper.
set -euo pipefail
[[ $EUID == 0 && -n ${SUDO_USER:-} && $SUDO_USER != root ]] || { echo "Run with sudo as your normal user."; exit 1; }
OWNER="$SUDO_USER"
GROUP="$(id -gn "$OWNER")"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$(systemctl show airspace-analytics.service -p User --value)" == "$OWNER" ]] || { echo "Run as the installed website user."; exit 1; }
[[ -x /usr/bin/nmcli && -x /usr/bin/ping ]] || { echo "NetworkManager and ping required."; exit 1; }
for profile in LightningFibre_F360_2.4GHz LightningFibre_F360_5GHz; do nmcli connection show id "$profile" >/dev/null || { echo "Missing saved profile: $profile"; exit 1; }; done
install -d -o root -g root -m 0755 /usr/local/lib/airspace-wifi /etc/airspace-wifi
install -o root -g root -m 0755 "$ROOT/scripts/wifi_switch_worker.py" /usr/local/lib/airspace-wifi/switch.py
if [[ ! -e /etc/airspace-wifi/preferred ]]; then printf "5\n" > /etc/airspace-wifi/preferred; chmod 644 /etc/airspace-wifi/preferred; fi
cat > /etc/tmpfiles.d/airspace-wifi.conf <<'EOF'
d /run/airspace-wifi 0755 root root -
EOF
systemd-tmpfiles --create /etc/tmpfiles.d/airspace-wifi.conf
cat > /etc/systemd/system/airspace-wifi.socket <<EOF
[Unit]
Description=Private Airspace Wi-Fi switch socket
[Socket]
ListenStream=/run/airspace-wifi/control.sock
SocketUser=$OWNER
SocketGroup=$GROUP
SocketMode=0600
Accept=yes
MaxConnections=4
[Install]
WantedBy=sockets.target
EOF
cat > /etc/systemd/system/airspace-wifi@.service <<'EOF'
[Unit]
Description=Airspace fixed Wi-Fi switch
[Service]
Type=simple
ExecStart=/usr/bin/python3 -I /usr/local/lib/airspace-wifi/switch.py
StandardInput=socket
StandardOutput=socket
StandardError=journal
PrivateTmp=true
EOF
cat > /etc/systemd/system/airspace-wifi-retry.service <<'EOF'
[Unit]
Description=Retry preferred Wi-Fi band if available
After=NetworkManager.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I /usr/local/lib/airspace-wifi/switch.py --retry
TimeoutStartSec=240
PrivateTmp=true
EOF
cat > /etc/systemd/system/airspace-wifi-retry.timer <<'EOF'
[Unit]
Description=Check preferred Wi-Fi band every 30 minutes
[Timer]
OnActiveSec=30min
OnUnitActiveSec=30min
AccuracySec=1min
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now airspace-wifi.socket airspace-wifi-retry.timer
echo "Wi-Fi switching enabled. Open Airspace Analytics Settings. No feeder was restarted."
