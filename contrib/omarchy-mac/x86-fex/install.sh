#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# x86-fex: FEX-Emu, muvm and (optionally) Steam through omarchy-steam-fex, on the J716s.
#   sudo bash install.sh --check        read-only: download the two edge packages to /var/tmp, verify sha256 and signature, list what
#                                       pacman would still need. Installs nothing.
#   sudo bash install.sh fex            deps from the Arch repos, then fex-emu 2604-2 and muvm 0.7.0-2 from Omarchy's EDGE repo (pinned, signed)
#   sudo bash install.sh steam          steam + omarchy-steam-fex from the stable repo (needs `fex` first); Vulkan is NOT touched
#   sudo bash install.sh --remove       remove steam, omarchy-steam-fex, muvm, fex-emu (the extra deps stay)
# Why edge: stable has omarchy-steam-fex 1.0.0-4 but not its dependencies muvm and FEX-Emu (pacman -S omarchy-steam-fex fails today).
# Why --assume-installed vulkan-driver: steam depends on a vulkan-driver provider; the only providers are generic ICD packages and the
# Aurora GPU stack is another agent's. steam's own game path goes through muvm/FEX, so the host ICD is not needed to install it.
# The 16 KiB host page size is why muvm exists: it runs a 4 KiB-page guest kernel (libkrunfw) for FEX and Steam.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
EDGE=https://pkgs.omarchy.org/edge/aarch64
DIR=/var/tmp/m5pro-x86-fex
declare -A SHA=(
  [fex-emu-2604-2-aarch64.pkg.tar.zst]=ab92b44c5a4d45168a7a85551bfe9760bc227248ee7ecda8dece2ef5ebe3e60c
  [muvm-0.7.0-2-aarch64.pkg.tar.zst]=f0edd087b5426c5e6b35e169e1d893e9712de3f8095b839e420029a4aa97ff35 )
DEPS="libkrun libkrunfw passt socat squashfuse squashfs-tools erofs-utils xxhash virglrenderer"
fetch() {
  mkdir -p "$DIR"; cd "$DIR"
  for f in "${!SHA[@]}"; do
    for g in "$f" "$f.sig"; do [ -e "$g" ] || curl -fsSL -o "$g" "$EDGE/$g"; done
    echo "${SHA[$f]}  $f" | sha256sum -c -
    pacman-key --verify "$f.sig" "$f"
  done
}
case "${1:-}" in
--check)
  fetch; echo "-- still missing from the repos side:"; pacman -T $DEPS || true
  echo "-- file conflicts check (nothing installed):"; pacman -U --print "$DIR"/fex-emu-2604-2-aarch64.pkg.tar.zst "$DIR"/muvm-0.7.0-2-aarch64.pkg.tar.zst 2>&1 | tail -5;;
fex)
  fetch
  pacman -S --needed --noconfirm $DEPS
  pacman -U --noconfirm "$DIR"/fex-emu-2604-2-aarch64.pkg.tar.zst "$DIR"/muvm-0.7.0-2-aarch64.pkg.tar.zst
  echo "next: as the user, FEXRootFSFetcher (downloads an x86-64 root filesystem into ~/.fex-emu/RootFS), then m5pro-x86-check --run";;
steam)
  command -v muvm >/dev/null && command -v FEXInterpreter >/dev/null || { echo "run '$0 fex' first" >&2; exit 1; }
  pacman -S --needed --noconfirm --assume-installed vulkan-driver=1.4 steam omarchy-steam-fex
  echo "launch: omarchy-launch-steam (first start downloads Steam's runtime; log in as usual)";;
--remove)
  pacman -R --noconfirm omarchy-steam-fex steam 2>/dev/null || true
  pacman -R --noconfirm muvm fex-emu;;
*) sed -n '2,8p' "$0"; exit 2;;
esac
