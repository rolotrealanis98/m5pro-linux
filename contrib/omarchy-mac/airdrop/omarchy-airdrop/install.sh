#!/usr/bin/env bash
# install.sh - put omarchy-airdrop on the MacBook (or take it off), as root, from the repo checkout on the Mac.
#   sudo contrib/omarchy-mac/airdrop/omarchy-airdrop/install.sh --user NAME [--remove] [--no-start]
# Lays files/ over / with install-item.sh, adds the AWDL probe (../aci-probe.py), the Trigger > AirDrop menu rows,
# the ufw rules (AirDrop: 8770-8771/tcp and 5353/udp in on awdl0; AirPlay: 7000,7001,7100 tcp+udp in on awdl0 and
# from private LAN ranges, 5353/udp from them for avahi), reloads NetworkManager's config and enables
# omarchy-airdropd, the sleep hook and the user agent. The AirPlay receiver needs UxPlay: ./install-uxplay.sh.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
OMAC=$(cd "$HERE/../.." && pwd)
USER_NAME=${SUDO_USER:-}; REMOVE=0; START=1
while [ $# -gt 0 ]; do
  case $1 in
    --user) USER_NAME=$2; shift 2;;
    --remove) REMOVE=1; shift;;
    --no-start) START=0; shift;;
    -h|--help) sed -n '2,6p' "$0"; exit 0;;
    *) echo "unknown argument $1" >&2; exit 2;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "pass --user NAME (the desktop user)" >&2; exit 2; }
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
MENU=$HOME_DIR/.config/omarchy/extensions/omarchy-menu.jsonc
LIB=/usr/local/lib/omarchy-airdrop
user_systemctl() { systemctl --user -M "$USER_NAME@" "$@"; }

ufw_rules() {  # $1 = allow | delete allow
  command -v ufw >/dev/null || return 0
  ufw $1 in on awdl0 to any port 8770:8771 proto tcp comment 'omarchy-airdrop' >/dev/null || true
  ufw $1 in on awdl0 to any port 5353 proto udp comment 'omarchy-airdrop mdns' >/dev/null || true
  # AirPlay (UxPlay, airplay_ports=7100,7000,7001): peer-to-peer on awdl0, and from private LANs with avahi's mDNS
  local proto net
  for proto in tcp udp; do
    ufw $1 in on awdl0 to any port 7000,7001,7100 proto $proto comment 'omarchy-airplay' >/dev/null || true
    for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
      ufw $1 from $net to any port 7000,7001,7100 proto $proto comment 'omarchy-airplay lan' >/dev/null || true
    done
  done
  for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
    ufw $1 from $net to any port 5353 proto udp comment 'omarchy-airplay lan mdns' >/dev/null || true
  done
}

menu_rows() {  # $1 = strip | replace: our block, from its comment line to the "trigger.airdrop.send" row (in place)
  python3 - "$MENU" "$1" "$HERE/menu-airdrop-rows.jsonc" <<'PY'
import re, sys
p, op, rows = sys.argv[1], sys.argv[2], open(sys.argv[3]).read().rstrip()
s = open(p).read()
pat = r'(\n,?\n)  // AirDrop \(m5pro-linux contrib/omarchy-mac/airdrop/omarchy-airdrop\).*?"trigger\.airdrop\.send"[^\n]*\n'
s = re.sub(pat, (lambda m: m.group(1) + rows + "\n") if op == "replace" else "\n", s, count=1, flags=re.S)
open(p, "w").write(s)
PY
}

if [ $REMOVE = 1 ]; then
  user_systemctl disable --now omarchy-airdrop-agent.service 2>/dev/null || true
  systemctl disable --now omarchy-airdropd.service omarchy-airdrop-sleep.service 2>/dev/null || true
  ufw_rules "delete allow"
  if [ -f "$MENU" ] && grep -qF '"trigger.airdrop.receive"' "$MENU"; then
    menu_rows strip; echo "  menu rows removed from $MENU"
  fi
  rm -f "$LIB/aci-probe.py"; rm -rf "$LIB/omarchy_airdrop/__pycache__"
  "$OMAC/install-item.sh" --remove --user "$USER_NAME" airdrop/omarchy-airdrop
  rmdir "$LIB/omarchy_airdrop" "$LIB/certs" "$LIB" /usr/share/folio/plugins/airdrop 2>/dev/null || true
  systemctl daemon-reload; nmcli general reload conf 2>/dev/null || true
  echo "removed (received files in ~/Downloads stay; /var/lib/omarchy-airdrop keeps the instance id and certificate)"
  exit 0
fi

# A reinstall must not back up our own previous copies as *.before-omarchy-mac (install-item.sh does that for any
# existing file, and --remove would then put the old copies back), and keeps the owner's edited config.
REINSTALL=0; [ -e "$LIB/omarchy_airdrop/__init__.py" ] && REINSTALL=1
[ -f /etc/omarchy-airdrop.conf ] && cp -p /etc/omarchy-airdrop.conf /etc/omarchy-airdrop.conf.keep
"$OMAC/install-item.sh" --user "$USER_NAME" airdrop/omarchy-airdrop
if [ -f /etc/omarchy-airdrop.conf.keep ]; then mv /etc/omarchy-airdrop.conf.keep /etc/omarchy-airdrop.conf; fi
if [ $REINSTALL = 1 ]; then
  (cd "$HERE/files" && find . -type f ! -path ./etc/NetworkManager/conf.d/90-awdl0-unmanaged.conf -print) | while read -r f; do
    rm -f "/${f#./}.before-omarchy-mac"
  done
fi
install -m 755 "$HERE/../aci-probe.py" "$LIB/aci-probe.py"
python3 -m compileall -q "$LIB/omarchy_airdrop" || true
nmcli general reload conf 2>/dev/null || true
# the airdrop-13 test rules (8771/tcp, 5353/udp on awdl0) are replaced by the ones above
if command -v ufw >/dev/null; then
  ufw delete allow in on awdl0 to any port 8771 proto tcp >/dev/null 2>&1 || true
  ufw delete allow in on awdl0 to any port 5353 proto udp >/dev/null 2>&1 || true
fi
ufw_rules allow
if [ -f "$MENU" ]; then
  if grep -qF '"trigger.airdrop.receive"' "$MENU" && ! cmp -s <(sed -n '/\/\/ AirDrop (m5pro-linux/,/"trigger.airdrop.send"/p' "$MENU") "$HERE/menu-airdrop-rows.jsonc"; then
    menu_rows replace; echo "  menu rows updated in $MENU"
  fi
  if grep -qF '"trigger.airdrop.receive"' "$MENU"; then echo "  menu rows already in $MENU"
  else
    [ -e "$MENU.before-omarchy-airdrop" ] || cp -p "$MENU" "$MENU.before-omarchy-airdrop"
    python3 - "$MENU" "$HERE/menu-airdrop-rows.jsonc" <<'PY'
import re, sys
path, rows = sys.argv[1], open(sys.argv[2]).read().rstrip()
text = open(path).read()
end = text.rindex("}")
body = re.sub(r"//[^\n]*", "", text[:end]).rstrip()
sep = "" if body.endswith(("{", ",")) else ","
open(path, "w").write(text[:end].rstrip() + "\n" + sep + "\n" + rows + "\n" + text[end:])
PY
    chown "$USER_NAME:" "$MENU"; echo "  menu rows added to $MENU (Trigger > AirDrop)"
  fi
else
  echo "  $MENU missing: menu rows not added"
fi
systemctl daemon-reload
systemctl enable omarchy-airdrop-sleep.service
if [ $START = 1 ]; then
  systemctl enable --now omarchy-airdropd.service
  user_systemctl daemon-reload || true
  user_systemctl enable --now omarchy-airdrop-agent.service || echo "  start the agent at the next login (systemctl --user enable --now omarchy-airdrop-agent)"
else
  systemctl enable omarchy-airdropd.service
  user_systemctl enable omarchy-airdrop-agent.service || true
fi
command -v uxplay >/dev/null || echo "  AirPlay receiver: UxPlay is not installed ($HERE/install-uxplay.sh --user $USER_NAME)"
echo "installed: omarchy-airdrop status | receive on | send FILE --to NAME | airplay on"
