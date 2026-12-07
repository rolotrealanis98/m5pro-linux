#!/usr/bin/env bash
# install-bluetooth.sh - the iPhone continuity items that use Bluetooth and Wi-Fi (pairing, notifications, calls,
# messages, hotspot) on a MacBook running Omarchy. Run on the Mac as root, from the desktop user's sudo.
#   sudo contrib/omarchy-mac/continuity/install-bluetooth.sh [--restart] [ITEM...]     install (default: all five)
#   sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove [--restart]       take everything off again
# Files go on through ../install-item.sh (backups *.before-omarchy-mac). The user services are enabled for the
# desktop user and the menu block is added. bluetoothd (the calls drop-in) and WirePlumber (the HF role) only
# restart with --restart, and only while no Bluetooth audio device is connected; otherwise the script says what
# to restart later. /etc/bluetooth/main.conf is not changed (a copy is kept as main.conf.before-continuity).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
ALL=(pairing notifications calls messages hotspot)
REMOVE=0; RESTART=0; ITEMS=()
for a in "$@"; do
  case $a in
    --remove) REMOVE=1;; --restart) RESTART=1;;
    -h|--help) sed -n '2,9p' "$0"; exit 0;;
    -*) echo "unknown option $a" >&2; exit 2;;
    *) ITEMS+=("$a");;
  esac
done
[ ${#ITEMS[@]} -gt 0 ] || ITEMS=("${ALL[@]}")
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }
U=${SUDO_USER:-}; [ -n "$U" ] && [ "$U" != root ] || { echo "run through sudo from the desktop user" >&2; exit 1; }
UID_U=$(id -u "$U"); HOME_U=$(getent passwd "$U" | cut -d: -f6)
as_user() { sudo -u "$U" env XDG_RUNTIME_DIR="/run/user/$UID_U" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$UID_U/bus" "$@"; }
UNITS=()
for i in "${ITEMS[@]}"; do
  case $i in
    notifications) UNITS+=(omarchy-iphone-notify.service);;
    calls) UNITS+=(omarchy-iphone-call.service);;
    messages) UNITS+=(omarchy-iphone-messages.service);;
  esac
done

bt_audio_busy() {  # a connected Bluetooth device (AirPods, the iPhone...) means: do not restart now
  [ -n "$(bluetoothctl devices Connected 2>/dev/null)" ]
}

restart_stack() {
  if [ $RESTART = 0 ]; then
    echo "not restarted (no --restart): run 'sudo systemctl restart bluetooth' and 'systemctl --user restart wireplumber'"
    echo "when no Bluetooth audio is playing, or log out and in"
    return
  fi
  if bt_audio_busy; then
    echo "a Bluetooth device is connected ($(bluetoothctl devices Connected | cut -d' ' -f3- | paste -sd, -)):"
    echo "not restarting bluetoothd/WirePlumber now; run this script again with --restart later"
    return
  fi
  systemctl restart bluetooth
  sleep 2
  as_user systemctl --user restart wireplumber
  echo "restarted bluetooth and WirePlumber"
}

if [ $REMOVE = 1 ]; then
  [ ${#UNITS[@]} -gt 0 ] && as_user systemctl --user disable --now "${UNITS[@]}" 2>/dev/null || true
  for i in "${ITEMS[@]}"; do "$ROOT/install-item.sh" --remove "continuity/$i"; done
  [[ " ${ITEMS[*]} " == *" hotspot "* ]] && as_user "$HERE/hotspot/menu/install-menu.sh" --remove
  systemctl daemon-reload
  as_user systemctl --user daemon-reload || true
  restart_stack
  exit 0
fi

command -v python3 >/dev/null || { echo "python3 missing" >&2; exit 1; }
python3 -c 'import gi; gi.require_version("Gio", "2.0")' 2>/dev/null || { echo "python-gobject missing: pacman -S --needed python-gobject" >&2; exit 1; }
for i in "${ITEMS[@]}"; do
  case $i in
    messages) command -v obexctl >/dev/null || [ -x /usr/lib/bluetooth/obexd ] || { echo "messages needs bluez-obex (pacman -S --needed bluez-obex)" >&2; exit 1; };;
    calls) command -v pw-loopback >/dev/null || { echo "calls needs pw-loopback (pipewire)" >&2; exit 1; };;
    hotspot) command -v nmcli >/dev/null || { echo "hotspot needs NetworkManager (nmcli)" >&2; exit 1; };;
  esac
done
cp -an /etc/bluetooth/main.conf /etc/bluetooth/main.conf.before-continuity 2>/dev/null || true
# Copies put on by hand before this installer existed carry the same marker: drop them so the backup is the stock file.
for f in /etc/systemd/system/bluetooth.service.d/continuity-hfp.conf \
         "$HOME_U/.config/wireplumber/wireplumber.conf.d/99-continuity-hfp-hf.conf"; do
  [ -f "$f" ] && [ ! -e "$f.before-omarchy-mac" ] && grep -q "contrib/omarchy-mac/continuity" "$f" && rm -f "$f"
done
for i in "${ITEMS[@]}"; do "$ROOT/install-item.sh" --user "$U" "continuity/$i"; done
systemctl daemon-reload
as_user systemctl --user daemon-reload || true
if [ ${#UNITS[@]} -gt 0 ] && ! as_user systemctl --user enable --now "${UNITS[@]}"; then
  echo "user services not started (no session bus?): as $U run  systemctl --user enable --now ${UNITS[*]}"
fi
[[ " ${ITEMS[*]} " == *" hotspot "* ]] && as_user "$HERE/hotspot/menu/install-menu.sh"
[[ " ${ITEMS[*]} " == *" calls "* ]] && restart_stack
echo "installed: ${ITEMS[*]}. Next (iPhone in hand): omarchy-iphone-pair, then see continuity/*/README.md"
