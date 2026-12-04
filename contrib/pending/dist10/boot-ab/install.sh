#!/bin/sh
# install.sh - m5pro-liveness on the MacBook (root). Ships as a DRY RUN (ACTION=log): it only logs what it would do. Arm it by hand.
#   sudo ./install.sh [--dry-run] [--remove]
set -eu
HERE=$(cd "$(dirname "$0")" && pwd); DRY=0; RM=0
for a in "$@"; do case $a in --dry-run) DRY=1;; --remove) RM=1;; *) echo "usage: $0 [--dry-run] [--remove]" >&2; exit 2;; esac; done
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run as root (or --dry-run)" >&2; exit 1; }
do_() { if [ "$DRY" = 1 ]; then echo "  would: $*"; else "$@"; fi; }
put() {
  if [ "$RM" = 1 ]; then [ -e "$2" ] && { echo "  rm $2"; do_ rm -f "$2"; }; return 0; fi
  echo "  $2"; do_ mkdir -p "$(dirname "$2")"
  [ -e "$2" ] && { echo "  (kept existing $2)"; return 0; }
  do_ install -m "$3" "$1" "$2"
}
put "$HERE/m5pro-liveness" /usr/local/sbin/m5pro-liveness 755
put "$HERE/files/etc/systemd/system/m5pro-liveness.service" /etc/systemd/system/m5pro-liveness.service 644
put "$HERE/files/etc/m5pro-liveness.conf.example" /etc/m5pro/liveness.conf 644
[ "$RM" = 1 ] && [ "$DRY" = 0 ] && { systemctl disable --now m5pro-liveness 2>/dev/null || true; systemctl daemon-reload; }
[ "$RM" = 1 ] || echo "next: m5pro-liveness once   (read-only probe timings); systemctl daemon-reload; systemctl enable --now m5pro-liveness  (ACTION=log: nothing is reset)"
