#!/bin/bash
# P3 colour on the J716s panel: Hyprland converts sRGB content to the panel's Display P3 (monitor preset "dp3").
# Run as the desktop user (no root):  bash install.sh        Undo:  bash install.sh --uninstall
# Edits only the panel's hl.monitor line in ~/.config/hypr/m5pro-dcp.lua (backup: m5pro-dcp.lua.before-p3) and
# only while the panel runs 10-bit (appledrm.fw27_3_edr=Y); at 8-bit the line is left as it is.
set -euo pipefail
F=${XDG_CONFIG_HOME:-$HOME/.config}/hypr/m5pro-dcp.lua
B=$F.before-p3
reload() { command -v hyprctl >/dev/null && hyprctl reload >/dev/null 2>&1 || true; }
if [ "${1:-}" = --uninstall ]; then
    [ -f "$B" ] || { echo "no $B: nothing to undo"; exit 0; }
    cp -p "$B" "$F"; reload; echo "restored $F (sRGB preset)"; exit 0
fi
[ -f "$F" ] || { echo "no $F (the m5pro-dcp profile is not installed)"; exit 1; }
if grep -q 'cm = hdr and "dp3"' "$F"; then echo "already installed"; exit 0; fi
grep -q 'hl.monitor({ output = out, .*bitdepth = hdr and 10 or 8 })' "$F" || {
    echo "the panel's monitor line in $F is not the expected one; edit by hand: add cm = \"dp3\" next to bitdepth"; exit 1; }
[ -e "$B" ] || cp -p "$F" "$B"
# Lua: cm = nil leaves the key out, so the 8-bit fallback keeps Hyprland's default preset.
sed -i 's|bitdepth = hdr and 10 or 8 })|bitdepth = hdr and 10 or 8, cm = hdr and "dp3" or nil })|' "$F"
reload
echo "installed: $(grep -c 'cm = hdr and "dp3"' "$F") panel monitor line(s) now use cm = \"dp3\" at 10-bit"
echo "check: hyprctl monitors -j | grep colorManagementPreset   (expect \"dp3\")"
