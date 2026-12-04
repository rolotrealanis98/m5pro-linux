#!/bin/bash
# SPDX-License-Identifier: MIT
# ap-1, run from the Studio on the booted n1-modes test kernel: first light of the N1 firmware's soft AP (ACI interface 4).
# Configure + start an AP on the station's own channel, let the owner look for it (and join it) from the iPhone, read the
# firmware's status, client list and events, stop. Nothing reads N1 registers, config space or halt files while it runs:
# the kernel log is streamed to the Studio; the n1-modes kernel takes any crash log itself.
#
#   ap-1-run.sh open                 open network "j716s-ap-test" (run 1)
#   ap-1-run.sh sae                  WPA3-SAE "j716s-ap-sae", password j716s-test-1 (run 2, only after run 1 gave status 0)
#   ap-1-run.sh collect STAMP        after a reboot: fetch the Mac's copy
#
# Needs: the n1-modes test kernel (aci_debug parameter, interface 4 allowed), the USB Ethernet cable in (second way in),
# contrib/omarchy-mac/airdrop/aci-probe.py and contrib/pending/wireless/n1-modes/ap-probe.py.
set -uo pipefail
MBP=${MBP:-/Volumes/m5pro/bench/session-20261123/mbp}
REPO=${REPO:-$(CDPATH= cd -- "$(dirname "$0")/../../../.." && pwd)}
AIR=$REPO/contrib/omarchy-mac/airdrop; APP=$REPO/contrib/pending/wireless/n1-modes/ap-probe.py
OP=${1:-}; shift || true
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}; [[ $OP == collect ]] && STAMP=${1:?collect STAMP}
LOCAL=/Volumes/m5pro/bench/n1-modes/ap-1/ap1-$STAMP; REMOTE=/root/ap1-$STAMP
mkdir -p "$LOCAL"; LOG=$LOCAL/run.log
mbp() { timeout 40 "$MBP" "$@"; }
say() { echo "### $(date +%FT%T) $*" | tee -a "$LOG"; }

step() {
  local label=$1; shift
  say "[$label] $*"
  mbp "cd /root; { echo '### [$label] $*'; timeout 8 $*; echo \"rc=\$?\"; } 2>&1 | tee -a $REMOTE/run.log" < /dev/null 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if ((rc != 0)) || tail -4 "$LOG" | grep -q -E '^rc=[1-9]|result -[0-9]'; then
    say "[$label] FAILED (ssh rc=$rc): stopping"
    finish; disarm; exit 1
  fi
}

finish() {
  say "[finish] collecting"
  mbp "mkdir -p $REMOTE/halt; for f in halt_info halt_crashlog halt_scratch; do cat /sys/kernel/debug/centauri/\$f > $REMOTE/halt/\$f 2>/dev/null; done
       D=\$(ls -d /sys/kernel/debug/ieee80211/phy*/ 2>/dev/null | tail -1); for f in aci_events aci_frames; do cat \$D\$f > $REMOTE/\$f 2>/dev/null; done
       journalctl -k -b --no-pager > $REMOTE/kernel.log; iw dev wlan0 link > $REMOTE/wlan0-link.txt 2>&1; sync; ls -la $REMOTE" < /dev/null 2>&1 | tee -a "$LOG"
  mbp "tar -C /root -cf - ap1-$STAMP" < /dev/null 2>/dev/null | tar -C "$LOCAL" -xf - 2>/dev/null
  [[ -s $LOCAL/ap1-$STAMP/halt/halt_info ]] && { say "[finish] a crash log was taken:"; tee -a "$LOG" < "$LOCAL/ap1-$STAMP/halt/halt_info"; }
}

disarm() {
  mbp "timeout 8 python3 /root/ap-probe.py stop >/dev/null 2>&1; python3 /root/aci-probe.py disable 2>/dev/null; systemctl stop ap1-watchdog 2>/dev/null
       echo aci_debug=\$(cat /sys/module/apple_centauri_t6050/parameters/aci_debug) watchdog=\$(systemctl is-active ap1-watchdog)" < /dev/null 2>&1 | tee -a "$LOG"
  [[ -n ${JPID:-} ]] && kill "$JPID" 2>/dev/null
}

upload() {
  local src=$1 dst=$2 want got
  want=$(wc -c < "$src" | tr -d ' ')
  mbp "cat > $dst" < "$src"
  got=$(mbp "wc -c < $dst" < /dev/null | tr -d ' \r')
  [[ $got == "$want" ]] || { say "upload of $dst: $got bytes, expected $want: stop"; exit 1; }
}

case $OP in
collect) finish; exit 0 ;;
open) SSID=j716s-ap-test; SEC=(--auth open) ;;
sae) SSID=j716s-ap-sae; SEC=(--auth sae --pass j716s-test-1) ;;
*) echo "usage: $0 open | sae | collect STAMP" >&2; exit 2 ;;
esac

say "ap-1 $OP: kernel, station channel"
mbp "uname -r; mkdir -p $REMOTE; test -e /sys/module/apple_centauri_t6050/parameters/aci_debug || { echo 'no aci_debug: not a probe kernel'; exit 3; }
     ip -br addr show enu1u2u2; iw dev wlan0 link | grep -E 'SSID|freq'" < /dev/null 2>&1 | tee -a "$LOG" || exit 1
FREQ=$(grep -m1 -E '^\s*freq:' "$LOG" | awk '{print int($2)}')
if ((FREQ >= 5000)); then CHAN=$(( (FREQ - 5000) / 5 )); elif ((FREQ >= 2412)); then CHAN=$(( (FREQ - 2407) / 5 )); else CHAN=6; fi
say "station on ${FREQ:-?} MHz: AP on channel $CHAN (same channel, no second channel for the firmware to schedule)"
upload "$AIR/aci-probe.py" /root/aci-probe.py
upload "$APP" /root/ap-probe.py
python3 -I "$APP" build --ssid "$SSID" --chan "$CHAN" "${SEC[@]}" | tee -a "$LOG" | grep -q PROBLEM && { say "payload check failed: stop"; exit 1; }

# Watchdog: reboot only when neither Wi-Fi nor the wire works for 90 s.
mbp "cat > /root/ap1-watchdog.sh" <<'WD'
#!/bin/bash
LOG=$1; GW=$(ip -4 route show default dev wlan0 | awk '{print $3; exit}'); last_ok=$(date +%s)
while true; do
  ok=0
  [ "$(cat /sys/class/net/wlan0/carrier 2>/dev/null)" = 1 ] && ping -c1 -W2 -I wlan0 "$GW" >/dev/null 2>&1 && ok=1
  [ "$(cat /sys/class/net/enu1u2u2/carrier 2>/dev/null)" = 1 ] && ip -4 -br addr show enu1u2u2 | grep -q '[0-9]\.' && ok=1
  now=$(date +%s); [ $ok = 1 ] && last_ok=$now
  [ $((now - last_ok)) -ge 90 ] && { echo "$(date -Is) no Wi-Fi and no wire for 90 s, rebooting" >> "$LOG"; sync; systemctl reboot; exit 0; }
  sleep 5
done
WD
mbp "chmod +x /root/ap1-watchdog.sh; touch $REMOTE/run.log; systemctl stop ap1-watchdog 2>/dev/null
     systemd-run --unit=ap1-watchdog --description='ap-1 watchdog' /root/ap1-watchdog.sh $REMOTE/watchdog.log
     python3 /root/aci-probe.py enable; echo aci_debug=\$(cat /sys/module/apple_centauri_t6050/parameters/aci_debug)" < /dev/null 2>&1 | tee -a "$LOG"
"$MBP" "journalctl -k -f -n 0 -o short-monotonic" < /dev/null > "$LOCAL/kernel-live.log" 2>&1 &
JPID=$!
trap 'disarm' EXIT

step configure python3 ap-probe.py configure 02:00:00:00:00:04
step start     python3 ap-probe.py start --ssid "$SSID" --chan "$CHAN" "${SEC[@]}"
step status    python3 ap-probe.py status
say ">>> OWNER: on the iPhone open Settings > Wi-Fi. Look for \"$SSID\" (up to 30 s), then tap it$([[ $OP == sae ]] && echo ', password j716s-test-1')."
say ">>> The iPhone will not get an address (no data path yet): that is expected. Leave it trying; the run goes on by itself."
for i in 1 2 3 4 5 6 7 8 9; do
  sleep 10
  say "[watch-$i] kernel log:"; tail -3 "$LOCAL/kernel-live.log" | tee -a "$LOG"
  if grep -q -E 'N1 crash logs taken|Wi-Fi firmware halted|lost transport|timed out' "$LOCAL/kernel-live.log"; then
    say "[watch-$i] firmware trouble in the kernel log; waiting 30 s for the crash log and the N1 reset"
    sleep 30; tail -20 "$LOCAL/kernel-live.log" | tee -a "$LOG"; finish; exit 0
  fi
  ((i % 3 == 0)) && mbp "cd /root; timeout 8 python3 ap-probe.py events | tail -5" < /dev/null 2>&1 | tee -a "$LOG"
done
step stations python3 ap-probe.py stations
step events   python3 ap-probe.py events
step stop     python3 ap-probe.py stop
sleep 2
step events2  python3 ap-probe.py events
finish
say "done: $LOCAL"
