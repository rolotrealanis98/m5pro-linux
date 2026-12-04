#!/bin/bash
# Install the m5pro desktop defaults on the J716s (staged 2026-11-16, not yet run). Idempotent; prints each step.
# Run as root on the MacBook from a copy of this folder:  bash apply.sh [USER]
#   USER: the desktop user (default: the logged-in desktop session's user; never the leftover "alarm" account).
# Leaves logind's new lid setting for the next boot (restarting logind would end the desktop session).
set -euo pipefail
cd "$(dirname "$0")"
# The logged-in desktop user, not the first /home entry: this machine still has the image's leftover "alarm" account.
U=${1:-$(loginctl list-sessions --no-legend 2>/dev/null | awk '$3 != "root" && $3 != "" {print $3; exit}')}
[ -n "$U" ] && [ "$U" != alarm ] || { echo "pass the desktop user: bash apply.sh USER"; exit 1; }
say() { echo "== $*"; }

say "system drop-ins and tools"
for f in $(cd files && find etc -type f); do install -Dm644 "files/$f" "/$f"; echo "   /$f"; done
for f in $(cd files && find usr -type f); do install -Dm755 "files/$f" "/$f"; echo "   /$f"; done

say "battery charge limit (default 80 %; m5pro-charge-limit full = 100 % until unplugged)"
if grep -q '^CHARGE_CONTROL_END_THRESHOLD=' /etc/udev/macsmc-battery.conf 2>/dev/null; then
  echo "   a saved limit exists: $(grep '^CHARGE_CONTROL_END_THRESHOLD=' /etc/udev/macsmc-battery.conf), left alone"
else
  echo 'CHARGE_CONTROL_END_THRESHOLD=80' > /etc/udev/macsmc-battery.conf
fi
udevadm control --reload
/usr/local/lib/m5pro/charge-limit-restore
/usr/local/bin/m5pro-charge-limit || echo "   no charge limit support in this kernel"

say "/boot read-only (Windows-side finding A1: systemd-gpt-auto-generator mounts the ESP read-write on access)"
if grep -qE '^[^#]\S*\s+/boot\s' /etc/fstab; then echo "   /etc/fstab already has a /boot line: left alone"; else
  ls /boot >/dev/null; ESPDEV=$(findmnt -no SOURCE -t vfat /boot); EP=$(blkid -s PARTUUID -o value "$ESPDEV")
  [ -n "$EP" ] || { echo "   could not read the ESP's PARTUUID: stopping"; exit 1; }
  echo "PARTUUID=$EP /boot vfat ro,fmask=0177,dmask=0077,nosuid,nodev,noexec,x-systemd.automount,x-systemd.idle-timeout=120 0 2" >> /etc/fstab
  echo "   added the /boot line for $ESPDEV; esp-put.sh still remounts read-write inside its own write"
  systemctl daemon-reload; systemctl stop boot.mount boot.automount 2>/dev/null || true; systemctl start boot.automount
  ls /boot >/dev/null; findmnt -no OPTIONS -t vfat /boot
fi

say "packages (wireless-regdb: Wi-Fi regulatory database; zram-generator: compressed swap)"
pacman -S --needed --noconfirm wireless-regdb zram-generator

say "sysctl, journald, zram"
sysctl --system >/dev/null 2>&1 || echo "   some sysctl keys are not in this kernel (Omarchy's fq/bbr: kernel options on j716s-config-omarchy); the rest are set"
systemctl restart systemd-journald
systemctl daemon-reload
systemctl start systemd-zram-setup@zram0.service || echo "   zram setup failed (see journalctl -u systemd-zram-setup@zram0)"
swapon --show

say "TRIM"
if [ "$(cat /sys/block/nvme0n1/queue/discard_max_bytes)" != 0 ]; then systemctl enable --now fstrim.timer; else echo "   the NVMe reports no discard: fstrim.timer left off"; fi

say "systemd-oomd (needs CONFIG_PSI: next6 and later)"
if [ -e /proc/pressure/memory ]; then systemctl enable --now systemd-oomd.service; else echo "   no /proc/pressure: left off"; fi

say "idle for $U: Omarchy's shell does it (no hypridle): screensaver at 2.5 min, lock at 5 min, panel off 5 s after the lock"
# The shell's idle service (plugins/services/idle) reads idle.screensaver / idle.lock (seconds, 0 = off) from
# shell.json and reloads it by itself; the lock screen blanks the panel 5 s after locking
# (omarchy-brightness-display off = hl.dsp.dpms disable, DCP cycle checked 2026-11-16). The screensaver was
# off from 2026-11-16 (software rendering on next4: ~7700 IPIs/s). With the GPU (2026-12-04, 12-03 daily) it
# runs at 3% CPU, the same as idle, with about 10000 more IPIs/s while it shows: Omarchy's 150 s again.
H=$(getent passwd "$U" | cut -d: -f6)
SJ=$H/.config/omarchy/shell.json
if [ -f "$SJ" ]; then
  [ -f "$SJ.before-m5pro-idle" ] || cp -p "$SJ" "$SJ.before-m5pro-idle"
  python3 - "$SJ" <<'EOF'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
idle = d.setdefault("idle", {})
idle["screensaver"] = 150
idle.setdefault("lock", 300)
open(p, "w").write(json.dumps(d, indent=2) + "\n")
print("   idle:", json.dumps(idle))
EOF
  chown "$U:$U" "$SJ"
else
  echo "   $SJ missing: idle left alone"
fi
# The bring-up never ran Omarchy's installer step install/config/lockscreen-pam.sh, so the lock screen refused
# every lock ("lock-denied: missing-pam" in the shell log). Its own helper writes the PAM file; the shell watches it.
if [ ! -f /etc/pam.d/omarchy-lock-password ]; then
  OMARCHY_INSTALL_USER=$U OMARCHY_PATH=/usr/share/omarchy /usr/bin/omarchy-apply-lock
fi
ls /etc/pam.d/omarchy-lock-password

say "Omarchy installer steps the bring-up skipped (install/config: locale, ssh keepalive/PATH, lockout limit, browser policy, chromium theme)"
# All 218 migrations were applied, but the one-time installer steps never ran (audit 2026-11-16). These six touch no
# boot, kernel or ESP file; locale.sh only acts while LANG is C/POSIX, the others are idempotent. Not run here on
# purpose: sddm, snapper (root is ext4), docker/ufw (owner's choice), hardware/apple (T2/SPI Macs; touches limine).
OMARCHY_PATH=/usr/share/omarchy OMARCHY_INSTALL=/usr/share/omarchy/install PATH=/usr/share/omarchy/bin:$PATH bash -c \
  'for s in locale ssh-keepalive ssh-command-path increase-lockout-limit browser-policy theme-system; do source "$OMARCHY_INSTALL/config/$s.sh" || echo "   $s failed"; done'

say "menu rows: System > Battery charge limit (user menu extension, backup .before-m5pro-battery)"
MENU=$H/.config/omarchy/extensions/omarchy-menu.jsonc
if [ ! -f "$MENU" ]; then echo "   $MENU missing: rows not added (see README)"
elif grep -q '"system.battery-limit"' "$MENU"; then echo "   rows already there"
else
  cp -p "$MENU" "$MENU.before-m5pro-battery"
  python3 - "$MENU" files/user/omarchy/menu-battery-rows.jsonc <<'EOF'
import re, sys
path, rows = sys.argv[1], open(sys.argv[2]).read().rstrip()
text = open(path).read()
end = text.rindex("}")
# The last meaningful character before the closing brace, ignoring // comments and whitespace.
body = re.sub(r"//[^\n]*", "", text[:end]).rstrip()
sep = "" if body.endswith(("{", ",")) else ","
open(path, "w").write(text[:end].rstrip() + "\n" + sep + "\n" + rows + "\n" + text[end:])
EOF
  chown "$U:$U" "$MENU"; echo "   added; Quickshell reloads the file by itself"
fi

say "regulatory database + country (m5pro-regdom.service; country from /etc/conf.d/wireless-regdom)"
if ! grep -q '^WIRELESS_REGDOM=' /etc/conf.d/wireless-regdom 2>/dev/null; then
  echo 'WIRELESS_REGDOM="US"' >> /etc/conf.d/wireless-regdom; echo "   country set to US (change it in /etc/conf.d/wireless-regdom)"
fi
systemctl daemon-reload; systemctl enable m5pro-regdom.service; systemctl restart m5pro-regdom.service
iw reg get | sed -n 2p

say "root fs: drop x-systemd.growfs (systemd-growfs-root failed on every boot; the partition is already full size)"
if grep -q 'x-systemd.growfs' /etc/fstab; then cp -p /etc/fstab /etc/fstab.before-m5pro-growfs; sed -i 's/,x-systemd\.growfs//; s/x-systemd\.growfs,//' /etc/fstab; systemctl daemon-reload; systemctl reset-failed systemd-growfs-root.service 2>/dev/null || true; fi
grep -E '\s/\s' /etc/fstab
say "done; lid setting takes effect at the next boot"
