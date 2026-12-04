#!/bin/bash
# Install True Tone + the Night Shift schedule on the MacBook. Run as root from a copy of this folder:  bash install.sh [USER] [--no-start]
# Undo: bash install.sh --uninstall [USER]   (the white point goes back to the panel's own when the service stops)
set -euo pipefail
cd "$(dirname "$0")"
[ "${1:-}" = --uninstall ] && { UN=1; shift; } || UN=0
U=${1:-$(loginctl list-sessions --no-legend 2>/dev/null | awk '$3 != "root" && $3 != "" {print $3; exit}')}
H=$(getent passwd "$U" | cut -d: -f6); UID_=$(id -u "$U")
MENU=$H/.config/omarchy/extensions/omarchy-menu.jsonc
R=(runuser -u "$U" -- env XDG_RUNTIME_DIR=/run/user/$UID_ DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$UID_/bus)
if [ $UN = 1 ]; then
    "${R[@]}" systemctl --user disable --now m5pro-colour.service || true
    rm -f "$H/.local/bin/m5pro-colour" "$H/.config/systemd/user/m5pro-colour.service" /etc/udev/rules.d/90-m5pro-colour.rules
    [ -f "$MENU.before-true-tone" ] && cp -p "$MENU.before-true-tone" "$MENU"
    "${R[@]}" systemctl --user daemon-reload
    echo "removed (config in ~/.config/m5pro-colour and state in ~/.local/state/m5pro-colour kept)"; exit 0
fi
install -m644 files/etc/udev/rules.d/90-m5pro-colour.rules /etc/udev/rules.d/90-m5pro-colour.rules
udevadm control --reload
# Apply the rule to the running DCP now (the built-in driver bound before the rule existed).
for f in /sys/bus/platform/drivers/apple-dcp/*/white_point_matrix; do
    [ -e "$f" ] && chgrp video "$f" && chmod 0664 "$f"
done
id -nG "$U" | grep -qw video || echo "note: $U is not in the video group; True Tone cannot write the white point"
install -o "$U" -g "$U" -m755 home/.local/bin/m5pro-colour "$H/.local/bin/m5pro-colour"
install -o "$U" -g "$U" -d "$H/.config/m5pro-colour"
[ -e "$H/.config/m5pro-colour/config.toml" ] || install -o "$U" -g "$U" -m644 home/.config/m5pro-colour/config.toml "$H/.config/m5pro-colour/config.toml"
install -o "$U" -g "$U" -m644 home/.config/systemd/user/m5pro-colour.service "$H/.config/systemd/user/m5pro-colour.service"
if [ -f "$MENU" ] && ! grep -q '"system.true-tone"' "$MENU"; then
    cp -p "$MENU" "$MENU.before-true-tone"
    python3 - "$MENU" menu-rows.jsonc <<'PY'
import sys
p, rows = sys.argv[1], open(sys.argv[2]).read()
s = open(p).read(); i = s.rstrip().rfind("}")
open(p, "w").write(s[:i].rstrip() + ",\n" + rows + "}\n")
PY
fi
"${R[@]}" systemctl --user daemon-reload
[ "${2:-}" = --no-start ] || "${R[@]}" systemctl --user enable --now m5pro-colour.service
echo installed
