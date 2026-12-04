#!/bin/sh
# install.sh - m5-crashlog on the MacBook (root): the autopsy at boot, the shipper, the journald sync drop-in. Undo: --remove.
#   sudo ./install.sh [--dry-run] [--remove] [--no-ship]      (--no-ship: autopsy + journald only; nothing leaves the machine)
# The shipper starts only if /etc/m5-crashlog.conf exists (copy files/etc/m5-crashlog.conf.example, set the receiver). Nothing is enabled
# until `systemctl enable --now m5-crashlog-autopsy` (printed at the end); journald picks up its drop-in at its next restart/boot.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd); DRY=0; RM=0; SHIP=1
for a in "$@"; do case $a in --dry-run) DRY=1;; --remove) RM=1;; --no-ship) SHIP=0;; *) echo "usage: $0 [--dry-run] [--remove] [--no-ship]" >&2; exit 2;; esac; done
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run as root (or --dry-run)" >&2; exit 1; }
do_() { if [ "$DRY" = 1 ]; then echo "  would: $*"; else "$@"; fi; }
put() { # src dst mode
  if [ "$RM" = 1 ]; then [ -e "$2" ] && { echo "  rm $2"; do_ rm -f "$2"; }; [ -e "$2.before-m5-crashlog" ] && do_ mv "$2.before-m5-crashlog" "$2"; return 0; fi
  echo "  $2"; do_ mkdir -p "$(dirname "$2")"
  [ -e "$2" ] && [ ! -e "$2.before-m5-crashlog" ] && do_ cp -p "$2" "$2.before-m5-crashlog"
  do_ install -m "$3" "$1" "$2"
}
put "$HERE/m5-crashlog" /usr/local/sbin/m5-crashlog 755
put "$HERE/files/etc/systemd/journald.conf.d/10-m5-sync.conf" /etc/systemd/journald.conf.d/10-m5-sync.conf 644
put "$HERE/files/etc/systemd/system/m5-crashlog-autopsy.service" /etc/systemd/system/m5-crashlog-autopsy.service 644
[ "$SHIP" = 1 ] && put "$HERE/files/etc/systemd/system/m5-crashlog-ship.service" /etc/systemd/system/m5-crashlog-ship.service 644
[ "$RM" = 1 ] && [ "$DRY" = 0 ] && { systemctl disable --now m5-crashlog-ship m5-crashlog-autopsy 2>/dev/null || true; systemctl daemon-reload; }
[ "$RM" = 1 ] || echo "next: systemctl daemon-reload; systemctl enable --now m5-crashlog-autopsy; [receiver set] systemctl enable --now m5-crashlog-ship"
