#!/usr/bin/env bash
# shellcheck disable=SC2015,SC2016
# Tests for omarchy-thunderbolt-bridge against a fake /sys and stub nmcli, ip, ufw, avahi-browse. Runs anywhere with
# bash 4+ (macOS with Homebrew bash, or the MacBook):  bash tests/test-cli.sh
set -u
# ok/bad always succeed, so A && ok || bad is if-then-else here; the stubs are written with literal $ on purpose.
HERE=$(cd "$(dirname "$0")" && pwd)
CLI=$HERE/../files/usr/local/bin/omarchy-thunderbolt-bridge
PASS=0; FAIL=0
T=$(mktemp -d "${TMPDIR:-/tmp}/tbb-test.XXXXXX"); trap 'rm -rf "$T"' EXIT

setup() {
  rm -rf "${T:?}"/*; mkdir -p "$T/bin" "$T/sys"
  export TBB_SYS=$T/sys PATH="$T/bin:$PATH" LOG=$T/calls STATE=$T/state
  : > "$LOG"; echo off > "$STATE"
  local dom=$T/sys/devices/platform/soc/2a1ac0000.acio/domain1
  mkdir -p "$dom/1-1/1-1.0" "$T/sys/bus/thunderbolt/devices" "$T/sys/class/net/thunderbolt0"
  echo "Mac17,15" > "$dom/1-1/device_name"; echo "40.0 Gb/s" > "$dom/1-1/rx_speed"; echo 2 > "$dom/1-1/rx_lanes"
  ln -s "$dom/1-1" "$T/sys/bus/thunderbolt/devices/1-1"
  ln -s "$dom/1-1/1-1.0" "$T/sys/class/net/thunderbolt0/device"
  cat > "$T/bin/nmcli" <<'S'
#!/usr/bin/env bash
echo "nmcli $*" >> "$LOG"
case "$*" in
  *"-g GENERAL.STATE con show Thunderbolt Bridge"*) [ "$(cat "$STATE")" = on ] && echo activated; exit 0;;
  *"-g ipv4.method,ipv4.addresses con show Thunderbolt Bridge"*) echo "manual"; echo "172.31.99.7/24"; exit 0;;
  *"con show Thunderbolt Bridge"*) exit 0;;
esac
exit 0
S
  cat > "$T/bin/ip" <<'S'
#!/usr/bin/env bash
echo "ip $*" >> "$LOG"
case "$*" in
  *"route show default"*) cat "$T_ROUTES" 2>/dev/null; exit 0;;
  *"addr show dev tbbridge0"*) echo "    inet 172.31.99.7/24 brd 172.31.99.255 scope global tbbridge0"; exit 0;;
  *"link show master tbbridge0"*) echo "22: thunderbolt0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 master tbbridge0 state UP"; exit 0;;
esac
exit 0
S
  printf '#!/usr/bin/env bash\necho "ufw $*" >> "$LOG"\n[ "$1" = status ] && echo "Anywhere on tbbridge0         ALLOW IN    Anywhere   # omarchy thunderbolt bridge"\nexit 0\n' > "$T/bin/ufw"
  printf '#!/usr/bin/env bash\necho "avahi-browse $*" >> "$LOG"\necho "=;tbbridge0;IPv4;Rolando\\\\039s\\\\032Mac\\\\032Studio\\\\032M5;SSH Remote Terminal;local;Rolandos-Mac-Studio-M5.local;172.31.99.6;22;"\necho "=;wlan0;IPv4;Other;SSH Remote Terminal;local;other.local;192.168.1.9;22;"\n' > "$T/bin/avahi-browse"
  chmod +x "$T/bin/"*
  export T_ROUTES=$T/routes; echo "default via 192.168.1.1 dev wlan0 proto dhcp metric 600" > "$T_ROUTES"
}
ok()   { PASS=$((PASS+1)); echo "ok   $1"; }
bad()  { FAIL=$((FAIL+1)); echo "FAIL $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | sed 's/^/     /'; }
has()  { grep -qF -- "$2" <<<"$1"; }

# 1. status names the port, the Mac and the link speed
setup; echo on > "$STATE"; out=$("$CLI" status 2>&1)
has "$out" "left-rear" && has "$out" "Mac17,15" && has "$out" "40 Gb/s x 2" && has "$out" "  address: 172.31.99.7/24" \
  && ok "status: port, peer, speed, address" || bad "status: port, peer, speed, address" "$out"

# 2. status lists the Macs seen on the bridge only (not other interfaces)
has "$out" "Rolandos-Mac-Studio-M5.local 172.31.99.6" && ! has "$out" "other.local" \
  && ok "status: peers on the bridge only" || bad "status: peers on the bridge only" "$out"

# 3. status warns when the default route goes through the bridge
setup; echo on > "$STATE"; echo "default via 172.31.99.6 dev tbbridge0" >> "$T_ROUTES"; out=$("$CLI" status 2>&1)
has "$out" "WARNING: a default route goes through the Thunderbolt Bridge" && ok "status: default route warning" \
  || bad "status: default route warning" "$out"

# 4. address CIDR: manual, the given address, never default; applied at once when on
setup; echo on > "$STATE"; "$CLI" address 172.31.99.9/24 >/dev/null 2>&1; c=$(cat "$LOG")
has "$c" "con mod Thunderbolt Bridge ipv4.method manual ipv4.addresses 172.31.99.9/24 ipv4.never-default yes" \
  && has "$c" "con up Thunderbolt Bridge" && ok "address: CIDR" || bad "address: CIDR" "$c"

# 5. address dhcp / link-local
setup; "$CLI" address dhcp >/dev/null 2>&1; c=$(cat "$LOG")
has "$c" 'ipv4.method auto ipv4.addresses  ipv4.never-default yes' && ! has "$c" "con up" \
  && ok "address: dhcp (not brought up while off)" || bad "address: dhcp (not brought up while off)" "$c"
setup; "$CLI" address link-local >/dev/null 2>&1; c=$(cat "$LOG")
has "$c" 'ipv4.method link-local ipv4.addresses  ipv4.never-default yes' && ok "address: link-local" \
  || bad "address: link-local" "$c"

# 6. address rejects anything else and changes nothing
for a in 172.31.99.9 300.1.1.1/24 172.31.99.9/33 "1.2.3.4/24;reboot" ""; do
  setup; "$CLI" address "$a" >/dev/null 2>&1; rc=$?; c=$(cat "$LOG")
  [ $rc = 2 ] && ! has "$c" "con mod" && ok "address: rejects '$a'" || bad "address: rejects '$a'" "rc=$rc $c"
done

# 7. toggle / on / off / is-on
setup; "$CLI" toggle >/dev/null 2>&1; has "$(cat "$LOG")" "con up Thunderbolt Bridge" && ok "toggle: off -> up" || bad "toggle: off -> up" "$(cat "$LOG")"
setup; echo on > "$STATE"; "$CLI" toggle >/dev/null 2>&1; has "$(cat "$LOG")" "con down Thunderbolt Bridge" && ok "toggle: on -> down" || bad "toggle: on -> down" "$(cat "$LOG")"
setup; "$CLI" is-on; [ $? = 1 ] && echo on > "$STATE" && "$CLI" is-on && ok "is-on: exit status" || bad "is-on: exit status"

# 7b. off stays off: neither profile autoconnects again until on
setup; echo on > "$STATE"; "$CLI" off >/dev/null 2>&1; c=$(cat "$LOG")
has "$c" "con mod Thunderbolt Bridge connection.autoconnect no" && has "$c" "con mod Thunderbolt Bridge port connection.autoconnect no" \
  && has "$c" "con down Thunderbolt Bridge" && ok "off: autoconnect off on both profiles" || bad "off: autoconnect off on both profiles" "$c"
setup; "$CLI" on >/dev/null 2>&1; c=$(cat "$LOG")
has "$c" "con mod Thunderbolt Bridge connection.autoconnect yes" && has "$c" "con mod Thunderbolt Bridge port connection.autoconnect yes" \
  && has "$c" "con up Thunderbolt Bridge" && ok "on: autoconnect on both profiles" || bad "on: autoconnect on both profiles" "$c"

# 9. unknown command
setup; "$CLI" frobnicate >/dev/null 2>&1; [ $? = 2 ] && ok "unknown command: exit 2" || bad "unknown command: exit 2"

echo "$PASS passed, $FAIL failed"; [ $FAIL = 0 ]
