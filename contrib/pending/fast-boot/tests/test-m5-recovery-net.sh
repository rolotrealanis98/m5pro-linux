#!/usr/bin/env bash
# shellcheck disable=SC2015,SC2016
# Tests for m5-recovery-net with a stub busybox (ip keeps per-interface state in files) and a fake /sys/class/net.
#   bash tests/test-m5-recovery-net.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd); SCRIPT=$HERE/../m5-recovery-net
PASS=0; FAIL=0; T=$(mktemp -d "${TMPDIR:-/tmp}/m5rn-test.XXXXXX"); trap 'rm -rf "$T"' EXIT
ok() { PASS=$((PASS+1)); echo "ok   $1"; }; bad() { FAIL=$((FAIL+1)); echo "FAIL $1"; [ -n "${2:-}" ] && printf '%s\n' "$2" | sed 's/^/     /'; }

setup() {
  rm -rf "${T:?}"/*; mkdir -p "$T/sys/class/net" "$T/ipstate"
  export M5RN_SYS=$T/sys M5RN_KMSG=$T/kmsg M5RN_STATE=$T/state M5RN_SECS=${1:-3} M5RN_BB=$T/busybox IPST=$T/ipstate LOG=$T/calls
  : > "$T/kmsg"; : > "$LOG"
  cat > "$T/busybox" <<'S'
#!/usr/bin/env bash
cmd=$1; shift
case $cmd in
  ip) echo "ip $*" >> "$LOG"
      case "$*" in
        "-4 addr show dev "*) n=${!#}; [ -f "$IPST/$n.addr" ] && echo "    inet $(cat "$IPST/$n.addr") scope global $n"; exit 0;;
        "addr add "*) a=$3; n=$5; [ -f "$IPST/$n.addr" ] && { echo "RTNETLINK answers: File exists" >&2; exit 2; }
                      echo "$a" > "$IPST/$n.addr"; exit 0;;
        "link set "*" up") n=$3; [ -f "$IPST/$n.upfail" ] && { rm "$IPST/$n.upfail"; exit 1; }; exit 0;;
        "addr flush dev "*) rm -f "$IPST/${!#}.addr"; exit 0;;
      esac; exit 0;;
  sleep) [ -x "$IPST/hook" ] && "$IPST/hook"; exit 0;;
  uname) echo not-the-packed-release; exit 0;;
  insmod) exit 1;;
  *) exec "$cmd" "$@";;
esac
S
  chmod +x "$T/busybox"
}
run() { REL=x bash "$SCRIPT" >/dev/null 2>&1; }
addr() { cat "$T/ipstate/$1.addr" 2>/dev/null; }

# 1. the first thunderbolt interface gets the address and is recorded
setup 2; mkdir "$T/sys/class/net/thunderbolt0"; run
[ "$(addr thunderbolt0)" = 172.31.99.7/24 ] && grep -qx thunderbolt0 "$T/state.ifs" && grep -q "thunderbolt0 up with" "$T/kmsg" \
  && ok "address on thunderbolt0" || bad "address on thunderbolt0" "$(cat "$T/kmsg" "$LOG")"

# 2. the interface is re-created (Mac re-links): the address comes back
setup 4; mkdir "$T/sys/class/net/thunderbolt0"
printf '#!/usr/bin/env bash\n[ -f "$IPST/done" ] || { rm -f "$IPST/thunderbolt0.addr"; touch "$IPST/done"; }\n' > "$T/ipstate/hook"; chmod +x "$T/ipstate/hook"
run
[ "$(addr thunderbolt0)" = 172.31.99.7/24 ] && ok "address back after the interface is re-created" || bad "address back after the interface is re-created" "$(cat "$T/kmsg")"

# 3. link up fails once: retried, and recorded for stop even so
setup 3; mkdir "$T/sys/class/net/thunderbolt0"; touch "$T/ipstate/thunderbolt0.upfail"; run
n=$(grep -c "link set thunderbolt0 up" "$LOG"); grep -qx thunderbolt0 "$T/state.ifs" && [ "$n" -ge 2 ] && grep -q "thunderbolt0 up with" "$T/kmsg" \
  && ok "link up retried and interface recorded" || bad "link up retried and interface recorded" "ups=$n $(cat "$T/kmsg")"

# 4. thunderbolt0 goes away and thunderbolt1 appears: the address follows
setup 4; mkdir "$T/sys/class/net/thunderbolt0"
printf '#!/usr/bin/env bash\n[ -f "$IPST/done" ] || { rm -rf "$M5RN_SYS/class/net/thunderbolt0" "$IPST/thunderbolt0.addr"; mkdir "$M5RN_SYS/class/net/thunderbolt1"; touch "$IPST/done"; }\n' > "$T/ipstate/hook"; chmod +x "$T/ipstate/hook"
run
[ "$(addr thunderbolt1)" = 172.31.99.7/24 ] && grep -qx thunderbolt1 "$T/state.ifs" && ok "address follows to thunderbolt1" || bad "address follows to thunderbolt1" "$(cat "$T/kmsg")"

# 5. stop flushes every recorded interface
setup 2; mkdir "$T/sys/class/net/thunderbolt0"; run; REL=x bash "$SCRIPT" stop >/dev/null 2>&1
[ -z "$(addr thunderbolt0)" ] && ok "stop flushes the address" || bad "stop flushes the address"

echo "$PASS passed, $FAIL failed"; [ $FAIL = 0 ]
