#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# audio-pkgs/install.sh: bankstown (the bass plugin of the Asahi speaker graphs) from Omarchy's edge repo, pinned and signed.
#   sudo bash install.sh            pacman -U bankstown 1.1.0-3 (one LV2 plugin under /usr/lib/lv2/bankstown.lv2; nothing else)
#   sudo bash install.sh --remove   pacman -R bankstown
# Why edge: Omarchy's stable repo has no bankstown; edge has it built for aarch64. It only adds a plugin file: no graph loads it
# until a graph that names it (graph-bankstown.json) is switched on, and the speaker path is speakerguardd v2, which does not.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ "${1:-}" = --remove ] && { pacman -R --noconfirm bankstown; exit 0; }
PKG=bankstown-1.1.0-3-aarch64.pkg.tar.zst
SHA=bdf6332d8f8312072e15c58002319ff1ee50aed1c9308387b1d6f95c83c1a14d   # from edge/aarch64/omarchy.db 2026-11-24
DIR=/var/tmp/m5pro-audio-pkgs; mkdir -p "$DIR"; cd "$DIR"
for f in "$PKG" "$PKG.sig"; do [ -e "$f" ] || curl -fsSL -o "$f" "https://pkgs.omarchy.org/edge/aarch64/$f"; done
echo "$SHA  $PKG" | sha256sum -c -
pacman-key --verify "$PKG.sig" "$PKG"
pacman -U --noconfirm "$PKG"
pacman -Ql bankstown
