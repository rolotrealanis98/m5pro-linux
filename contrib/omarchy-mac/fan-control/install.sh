#!/bin/bash
# Install m5pro-fan on the MacBook. Run as root from a copy of this folder:  bash install.sh [USER]
# Needs a kernel with the J716s fan-control branch (j716s-fan-control) to set speeds; reading works on any kernel with
# the SMC sensors. Installing earlier is harmless: `m5pro-fan set` then says the target is not writable.
# Undo: bash install.sh --uninstall [USER]   (hands the fans back first; the m5fan group and the user's membership stay,
#       remove them with `gpasswd -d USER m5fan; groupdel m5fan` if wanted)
set -euo pipefail
cd "$(dirname "$0")"
[ "${1:-}" = --uninstall ] && { UN=1; shift; } || UN=0
U=${1:-$(loginctl list-sessions --no-legend 2>/dev/null | awk '$3 != "root" && $3 != "" {print $3; exit}')}
H=$(getent passwd "$U" | cut -d: -f6)
MENU=$H/.config/omarchy/extensions/omarchy-menu.jsonc
RULE=/etc/udev/rules.d/90-m5pro-fan.rules
if [ $UN = 1 ]; then
    for t in /sys/class/hwmon/hwmon*/fan*_target; do [ -w "$t" ] && echo 0 > "$t" || true; done
    runuser -u "$U" -- env XDG_RUNTIME_DIR=/run/user/$(id -u "$U") systemctl --user stop m5pro-fan-hold 2>/dev/null || true
    rm -f "$H/.local/bin/m5pro-fan" "$RULE"
    [ -f "$MENU.before-fan" ] && cp -p "$MENU.before-fan" "$MENU"
    udevadm control --reload
    echo "removed"; exit 0
fi
getent group m5fan >/dev/null || groupadd --system m5fan
id -nG "$U" | tr ' ' '\n' | grep -qx m5fan || { usermod -aG m5fan "$U"; echo "added $U to m5fan: takes effect at the next login"; }
install -m644 files/etc/udev/rules.d/90-m5pro-fan.rules "$RULE"
install -d -o "$U" -g "$U" "$H/.local/bin"
install -o "$U" -g "$U" -m755 home/.local/bin/m5pro-fan "$H/.local/bin/m5pro-fan"
udevadm control --reload
# This boot: what the rule does at the next one.
for t in /sys/class/hwmon/hwmon*/fan*_target; do
    [ "$(cat "$(dirname "$t")/name" 2>/dev/null)" = macsmc_hwmon ] && chgrp m5fan "$t" && chmod 0664 "$t"
done
if [ -f "$MENU" ] && ! grep -q '"system.fan-boost"' "$MENU"; then
    cp -p "$MENU" "$MENU.before-fan"
    python3 - "$MENU" menu-rows.jsonc <<'PY'
import sys
p, rows = sys.argv[1], open(sys.argv[2]).read()
s = open(p).read(); i = s.rstrip().rfind("}")
open(p, "w").write(s[:i].rstrip() + ",\n" + rows + "}\n")
PY
fi
echo installed
