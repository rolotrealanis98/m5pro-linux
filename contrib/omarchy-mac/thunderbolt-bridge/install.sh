#!/bin/bash
# Install the Thunderbolt Bridge on the MacBook. Run as root from a copy of this folder:  bash install.sh [USER]
# Undo: bash install.sh --uninstall [USER]
set -euo pipefail
cd "$(dirname "$0")"
[ "${1:-}" = --uninstall ] && { UN=1; shift; } || UN=0
U=${1:-$(loginctl list-sessions --no-legend 2>/dev/null | awk '$3 != "root" && $3 != "" {print $3; exit}')}
H=$(getent passwd "$U" | cut -d: -f6)
MENU=$H/.config/omarchy/extensions/omarchy-menu.jsonc
NMC=/etc/NetworkManager/system-connections
BR=tbbridge0
FILES=(/etc/NetworkManager/conf.d/60-thunderbolt-bridge.conf /usr/local/bin/omarchy-thunderbolt-bridge)

if [ "$UN" = 1 ]; then
    nmcli con down "Thunderbolt Bridge" 2>/dev/null || true
    rm -f "$NMC/thunderbolt-bridge.nmconnection" "$NMC/thunderbolt-bridge-port.nmconnection" "${FILES[@]}"
    ufw delete allow in on $BR >/dev/null 2>&1 || true
    [ -f "$MENU.before-thunderbolt-bridge" ] && cp -p "$MENU.before-thunderbolt-bridge" "$MENU"
    nmcli general reload conf 2>/dev/null || true; nmcli con reload
    echo "removed (a Thunderbolt link gets NetworkManager's automatic DHCP profile again)"; exit 0
fi

install -m644 files/etc/NetworkManager/conf.d/60-thunderbolt-bridge.conf /etc/NetworkManager/conf.d/
install -m755 files/usr/local/bin/omarchy-thunderbolt-bridge /usr/local/bin/
# NetworkManager ignores keyfiles that are not root's and 0600
install -o root -g root -m600 files$NMC/thunderbolt-bridge.nmconnection files$NMC/thunderbolt-bridge-port.nmconnection $NMC/

# The automatic "Wired connection N" NetworkManager made in memory for a Thunderbolt link (never saved to disk)
nmcli -t -f UUID,DEVICE,FILENAME con show | while IFS=: read -r uuid dev file; do
    case "$dev:$file" in thunderbolt*:/run/*) nmcli con delete "$uuid" >/dev/null && echo "removed NetworkManager's automatic profile on $dev";; esac
done
nmcli general reload conf; nmcli con reload

if command -v ufw >/dev/null && ufw status | grep -q "^Status: active"; then
    ufw allow in on $BR comment 'omarchy thunderbolt bridge' >/dev/null
fi
if [ -f "$MENU" ] && ! grep -q '"setup.thunderbolt-bridge"' "$MENU"; then
    cp -p "$MENU" "$MENU.before-thunderbolt-bridge"
    python3 - "$MENU" menu-rows.jsonc <<'PY'
import sys
p, rows = sys.argv[1], open(sys.argv[2]).read()
s = open(p).read(); i = s.rstrip().rfind("}")
open(p, "w").write(s[:i].rstrip() + ",\n" + rows + "}\n")
PY
fi
nmcli con up "Thunderbolt Bridge" >/dev/null || echo "Thunderbolt Bridge did not come up now; it comes up with the next Thunderbolt link"
/usr/local/bin/omarchy-thunderbolt-bridge status
