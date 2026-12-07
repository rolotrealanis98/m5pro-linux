#!/usr/bin/env bash
# install-uxplay.sh - install UxPlay (the AirPlay server behind `omarchy-airdrop airplay`) on Arch Linux ARM, as root.
#   sudo contrib/omarchy-mac/airdrop/omarchy-airdrop/install-uxplay.sh --user NAME [--version X.Y.Z | --git]
# Builds the AUR package `uxplay` (FDH2/UxPlay, GPLv3; not vendored here), or with --git `uxplay-git` (upstream master:
# needed for PIN pairing with macOS 27 senders, whose SRP proof is 20 bytes; 1.73.7 wants 64 and fails with "Client
# Authentication Failure (client_proof_len 20 invalid)", airplay-21), as NAME with makepkg and installs it with
# pacman -U, plus the GStreamer pieces it uses on the J716s: gst-plugins-bad (v4l2slh264dec/v4l2slh265dec, the AVD
# stateless decoder) and gst-plugin-va (vah264dec, VA-API through libva-v4l2-request). Nothing else on the system is
# upgraded. When the package mirror is behind the local sync database (404 on a dependency), the dependencies are
# downloaded with a fresh private copy of the sync database (checkupdates' CHECKUPDATES_DB) and installed with
# pacman -U, instead of a partial `pacman -Sy`.
set -euo pipefail
USER_NAME=${SUDO_USER:-}; VERSION=""; PKGNAME=uxplay
while [ $# -gt 0 ]; do
  case $1 in
    --user) USER_NAME=$2; shift 2;;
    --version) VERSION=$2; shift 2;;
    --git) PKGNAME=uxplay-git; shift;;
    -h|--help) sed -n '2,11p' "$0"; exit 0;;
    *) echo "unknown argument $1" >&2; exit 2;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "pass --user NAME (makepkg does not run as root)" >&2; exit 2; }
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)

DEPS=(cmake git glib2 openssl libplist avahi libx11 dbus gstreamer gst-plugins-base gst-plugins-base-libs
      gst-plugins-good gst-plugins-bad gst-libav gst-plugin-va)
if ! pacman -S --needed --noconfirm "${DEPS[@]}"; then
  echo "pacman -S failed (mirror behind the local database?): retrying with a fresh private sync database" >&2
  DB=/var/lib/omarchy-uxplay-db
  rm -rf "$DB"; mkdir -p "$DB"
  CHECKUPDATES_DB=$DB checkupdates >/dev/null 2>&1 || true
  [ -d "$DB/sync" ] || { echo "could not refresh a private sync database (pacman-contrib's checkupdates)" >&2; exit 1; }
  mapfile -t URLS < <(pacman -Sp --needed --dbpath "$DB" "${DEPS[@]}")
  if [ ${#URLS[@]} -gt 0 ]; then
    pacman -Sw --noconfirm --needed --dbpath "$DB" "${DEPS[@]}"
    FILES=(); for u in "${URLS[@]}"; do FILES+=("/var/cache/pacman/pkg/${u##*/}"); done
    pacman -U --noconfirm --needed "${FILES[@]}"
  fi
  rm -rf "$DB"
fi

if pacman -Q "$PKGNAME" >/dev/null 2>&1 && [ -z "$VERSION" ] && [ "$PKGNAME" = uxplay ]; then
  echo "uxplay already installed: $(pacman -Q uxplay)"; exit 0
fi
WORK=$HOME_DIR/aur/$PKGNAME
if [ -d "$WORK/.git" ]; then
  sudo -u "$USER_NAME" git -C "$WORK" pull -q --ff-only
else
  sudo -u "$USER_NAME" mkdir -p "$HOME_DIR/aur"
  sudo -u "$USER_NAME" git clone -q "https://aur.archlinux.org/$PKGNAME.git" "$WORK"
fi
if [ -n "$VERSION" ] && ! grep -q "^pkgver=$VERSION$" "$WORK/PKGBUILD"; then
  echo "the AUR PKGBUILD is $(grep ^pkgver= "$WORK/PKGBUILD"), not $VERSION" >&2; exit 1
fi
(cd "$WORK" && sudo -u "$USER_NAME" makepkg -f --noconfirm >"$WORK/build.log" 2>&1) || {
  tail -20 "$WORK/build.log" >&2; exit 1; }
PKG=$(ls -t "$WORK"/"$PKGNAME"-[0-9r]*.pkg.tar.* | head -1)
OTHER=uxplay-git; [ "$PKGNAME" = uxplay-git ] && OTHER=uxplay
# the two conflict, and pacman --noconfirm answers "no" to removing the other one
if pacman -Q "$OTHER" >/dev/null 2>&1; then pacman -Rdd --noconfirm "$OTHER"; fi
pacman -U --noconfirm "$PKG"
uxplay -v 2>&1 | head -1
