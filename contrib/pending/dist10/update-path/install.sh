#!/bin/sh
# install.sh - put the update guard on the MacBook (root), or take it off again. Nothing is enabled or started; the hooks act on
# the NEXT pacman transaction. Existing files are kept once as FILE.before-update-guard.
#   sudo ./install.sh [--user NAME] [--dry-run] [--remove]
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
U=${SUDO_USER:-}; DRY=0; RM=0
while [ $# -gt 0 ]; do case $1 in --user) U=$2; shift 2;; --dry-run) DRY=1; shift;; --remove) RM=1; shift;; *) echo "usage: $0 [--user N] [--dry-run] [--remove]" >&2; exit 2;; esac; done
[ -n "$U" ] || { echo "pass --user NAME" >&2; exit 2; }
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run as root (or --dry-run)" >&2; exit 1; }
H=$(getent passwd "$U" | cut -d: -f6); [ -d "$H" ] || { echo "no home for $U" >&2; exit 1; }
do_() { if [ "$DRY" = 1 ]; then echo "  would: $*"; else "$@"; fi; }
put() { # src dst mode
  if [ "$RM" = 1 ]; then
    [ -e "$2" ] && { echo "  rm $2"; do_ rm -f "$2"; }
    [ -e "$2.before-update-guard" ] && do_ mv "$2.before-update-guard" "$2"
    return 0
  fi
  echo "  $2"; do_ mkdir -p "$(dirname "$2")"
  [ -e "$2" ] && [ ! -e "$2.before-update-guard" ] && do_ cp -p "$2" "$2.before-update-guard"
  do_ install -m "$3" "$src_" "$2"
}
f() { src_=$1; put "$1" "$2" "$3"; }
f "$HERE/m5pro-update-guard" /usr/local/sbin/m5pro-update-guard 755
f "$HERE/files/usr/local/sbin/m5pro-update-guard-as-user" /usr/local/sbin/m5pro-update-guard-as-user 755
f "$HERE/m5pro-update-dry-run" /usr/local/bin/m5pro-update-dry-run 755
for h in 11-m5pro-custom-baseline 20-m5pro-soname-guard; do f "$HERE/files/etc/pacman.d/hooks/$h.hook" "/etc/pacman.d/hooks/$h.hook" 644; done
for c in custom-paths.conf guard.conf keep-pkgs.txt; do f "$HERE/files/etc/m5pro/safe-update/$c" "/etc/m5pro/safe-update/$c" 644; done
f "$HERE/files/home/.config/omarchy/hooks/post-update.d/92-m5pro-custom-verify" "$H/.config/omarchy/hooks/post-update.d/92-m5pro-custom-verify" 644
[ "$DRY" = 1 ] || [ "$RM" = 1 ] || chown "$U": "$H/.config/omarchy/hooks/post-update.d/92-m5pro-custom-verify"
if [ "$RM" = 0 ] && [ "$DRY" = 0 ]; then
  echo "  first baseline (as $U):"; runuser -u "$U" -- /usr/local/sbin/m5pro-update-guard bless
fi
echo "done. Read-only check: m5pro-update-dry-run"
