#!/usr/bin/env bash
# install-uxplay.sh - install UxPlay (the AirPlay server behind `omarchy-airdrop airplay`) on Arch Linux ARM, as root.
#   sudo contrib/omarchy-mac/airdrop/omarchy-airdrop/install-uxplay.sh --user NAME [--release [--version X.Y.Z]]
# Builds the AUR package `uxplay-git` (FDH2/UxPlay master, GPLv3; not vendored here) with patches/uxplay-pin-mode.diff
# and avahi's dns_sd (-DUSE_DNS_SD=1, so `airplay_lan=no` keeps it off the LAN as with 1.73.7), as NAME with makepkg,
# and installs it with pacman -U. Master is needed: peer-to-peer AirPlay from a Mac always pairs with a PIN, and 1.73.7
# rejects macOS 27's 20-byte SRP proof ("Client Authentication Failure (client_proof_len 20 invalid)", airplay-21);
# the patch fixes master's crash right after a successful PIN pairing (SETUP -> pairing_digest_verify(NULL), FDH2/UxPlay
# issue 646) and closes a PIN bypass (airplay-22). --release builds the AUR release package `uxplay` (1.73.7) instead:
# LAN AirPlay without a PIN only. Also installs the GStreamer pieces it uses on the J716s: gst-plugins-bad
# (v4l2slh264dec/v4l2slh265dec, the AVD
# stateless decoder) and gst-plugin-va (vah264dec, VA-API through libva-v4l2-request). Nothing else on the system is
# upgraded. When the package mirror is behind the local sync database (404 on a dependency), the dependencies are
# downloaded with a fresh private copy of the sync database (checkupdates' CHECKUPDATES_DB) and installed with
# pacman -U, instead of a partial `pacman -Sy`.
set -euo pipefail
USER_NAME=${SUDO_USER:-}; VERSION=""; PKGNAME=uxplay-git
PATCH=$(cd "$(dirname "$0")" && pwd)/patches/uxplay-pin-mode.diff
while [ $# -gt 0 ]; do
  case $1 in
    --user) USER_NAME=$2; shift 2;;
    --version) VERSION=$2; shift 2;;
    --git) PKGNAME=uxplay-git; shift;;          # the default (kept for older notes)
    --release) PKGNAME=uxplay; shift;;
    -h|--help) sed -n '2,14p' "$0"; exit 0;;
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

# pacman -Q NAME also matches packages that provide NAME (uxplay-git provides uxplay): compare exact names
installed() { pacman -Qq 2>/dev/null | grep -qx "$1"; }
if installed "$PKGNAME" && [ -z "$VERSION" ] && [ "$PKGNAME" = uxplay ]; then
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
if [ "$PKGNAME" = uxplay-git ]; then
  # fetch and extract master, patch it, seed the CMake cache with the dns_sd backend, then build what is there
  (cd "$WORK" && sudo -u "$USER_NAME" makepkg -o -f --noconfirm >"$WORK/build.log" 2>&1) || {
    tail -20 "$WORK/build.log" >&2; exit 1; }
  SRC=$WORK/src/UxPlay
  if sudo -u "$USER_NAME" patch -d "$SRC" -p1 -R --dry-run -s -f < "$PATCH" >/dev/null 2>&1; then
    echo "uxplay-pin-mode.diff: already in this tree"
  elif sudo -u "$USER_NAME" patch -d "$SRC" -p1 --dry-run -s -f < "$PATCH" >/dev/null; then
    sudo -u "$USER_NAME" patch -d "$SRC" -p1 -s < "$PATCH" && echo "uxplay-pin-mode.diff applied"
  else
    echo "uxplay-pin-mode.diff does not apply to UxPlay master $(git -C "$SRC" log -1 --format=%h 2>/dev/null)" \
      "(upstream changed): check FDH2/UxPlay issue 646 and refresh the patch" >&2; exit 1
  fi
  sudo -u "$USER_NAME" cmake -B "$WORK/src/build" -S "$SRC" -W no-dev -D USE_DNS_SD=1 >>"$WORK/build.log" 2>&1 || {
    tail -20 "$WORK/build.log" >&2; exit 1; }
  (cd "$WORK" && sudo -u "$USER_NAME" makepkg -e -f --noconfirm >>"$WORK/build.log" 2>&1) || {
    tail -20 "$WORK/build.log" >&2; exit 1; }
else
  (cd "$WORK" && sudo -u "$USER_NAME" makepkg -f --noconfirm >"$WORK/build.log" 2>&1) || {
    tail -20 "$WORK/build.log" >&2; exit 1; }
fi
PKG=$(ls -t "$WORK"/"$PKGNAME"-[0-9r]*.pkg.tar.* | head -1)
OTHER=uxplay-git; [ "$PKGNAME" = uxplay-git ] && OTHER=uxplay
# the two conflict, and pacman --noconfirm answers "no" to removing the other one
if installed "$OTHER"; then pacman -Rdd --noconfirm "$OTHER"; fi
pacman -U --noconfirm "$PKG"
uxplay -v 2>&1 | head -1
[ "$PKGNAME" = uxplay-git ] && { ldd /usr/bin/uxplay | grep -q libdns_sd || {
  echo "warning: /usr/bin/uxplay is not linked with avahi's dns_sd: airplay_lan=no will not keep it off the LAN" >&2; }; }
true
