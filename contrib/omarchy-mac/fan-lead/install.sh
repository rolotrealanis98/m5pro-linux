#!/bin/bash
# m5pro-fan-lead: install or remove (root).   sudo bash install.sh | sudo bash install.sh --uninstall
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
if [ "${1:-}" = --uninstall ]; then
  systemctl disable --now m5pro-fan-lead.service 2>/dev/null || true
  rm -f /usr/local/sbin/m5pro-fan-lead /etc/systemd/system/m5pro-fan-lead.service
  systemctl daemon-reload
  echo "removed; the fans are with the SMC"
  exit 0
fi
[ -e /sys/module/macsmc_hwmon/parameters/fan_lease_s ] || echo "note: this kernel has no fan lease (j716s-fan-control): the service will not start until it does"
install -Dm755 "$D/files/usr/local/sbin/m5pro-fan-lead" /usr/local/sbin/m5pro-fan-lead
install -Dm644 "$D/files/etc/systemd/system/m5pro-fan-lead.service" /etc/systemd/system/m5pro-fan-lead.service
systemctl daemon-reload
systemctl enable --now m5pro-fan-lead.service
/usr/local/sbin/m5pro-fan-lead status
