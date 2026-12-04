#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# audio-pkgs/build.sh: build aurora-audio-j716 from the repo files, and compare it with what is installed. Needs no root.
#   ./build.sh            stage the sources, makepkg, print the package contents
#   ./build.sh --compare  also compare each packaged file with the installed copy (sha256): "same" means pacman -U --overwrite
#                         would change nothing on disk and only adopt the files; "DIFFERS" lists files to review first
# Work dir: $WORK (default ~/m5pro-audio-pkgs). Nothing is installed here.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
SRC=$REPO/contrib/validated/desktop/audio
WORK=${WORK:-$HOME/m5pro-audio-pkgs}
mkdir -p "$WORK/src/ucm/j716" "$WORK/src/wireplumber"
cp "$HERE/pkg/PKGBUILD" "$WORK/PKGBUILD"
cp "$SRC/ucm/MacBook Pro J716.conf" "$WORK/src/ucm/"
cp "$SRC/ucm/j716/"*.conf "$WORK/src/ucm/j716/"
cp "$SRC/wireplumber/99-asahi-j716-jack.conf" "$SRC/wireplumber/99-asahi-j716-bluetooth.conf" "$WORK/src/wireplumber/"
(cd "$WORK" && tar cf src.tar src && makepkg -f --noconfirm --skipinteg 2>&1 | tail -5)
PKG=$(ls -t "$WORK"/aurora-audio-j716-*.pkg.tar.* | head -1)
echo "built $PKG"; pacman -Qlp "$PKG"
[ "${1:-}" = --compare ] || exit 0
echo "== compare with the installed files"
tmp=$(mktemp -d); bsdtar -xf "$PKG" -C "$tmp" usr
( cd "$tmp" && find usr -type f -print0 | while IFS= read -r -d '' f; do
    if [ ! -e "/$f" ]; then echo "missing on disk: /$f"
    elif [ "$(sha256sum "$tmp/$f" | cut -d' ' -f1)" = "$(sha256sum "/$f" | cut -d' ' -f1)" ]; then echo "same:     /$f ($(pacman -Qoq "/$f" 2>/dev/null || echo unowned))"
    else echo "DIFFERS:  /$f"; fi
  done )
rm -rf "$tmp"
