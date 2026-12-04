#!/bin/bash
# SPDX-License-Identifier: MIT
# airdrop-8, run from the Studio on the booted n1-modes test kernel: check the N1 crash-log DMA on a healthy N1, then start
# the firmware's AWDL as airdrop-7 did and let the KERNEL capture a halt. Nothing on the Mac reads N1 registers, config
# space or debugfs halt files while AWDL runs: the kernel log is streamed to the Studio, everything else is read at the end.
#
#   airdrop-8-run.sh preflight          WDMA crash-log copy on the healthy N1 (writes debugfs centauri/crashlog_collect)
#   airdrop-8-run.sh run [--force]      preflight, then the AWDL run (owner + iPhone with AirDrop "Everyone" present)
#   airdrop-8-run.sh collect STAMP      after a reboot: fetch the Mac's copy and decode it
#
# Needs: the n1-modes test kernel (debugfs /sys/kernel/debug/centauri/crashlog_collect), contrib/omarchy-mac/airdrop/
# {aci-probe.py,n1-crashlog.py}, the USB Ethernet cable in (second way in; the watchdog below reboots only when Wi-Fi and
# the wire are both down for 90 s).
set -uo pipefail
MBP=${MBP:-/Volumes/m5pro/bench/session-20261123/mbp}
AIR=${AIR:-$(CDPATH= cd -- "$(dirname "$0")/../../../omarchy-mac/airdrop" && pwd)}
FTAB=${FTAB:-/Volumes/m5pro/bench/airdrop/fw/j716s-ftab.bin}
OP=${1:-}; shift || true
FORCE=0; [[ ${1:-} == --force ]] && FORCE=1
STAMP=${STAMP:-$(date +%Y%m%d-%H%M%S)}; [[ $OP == collect ]] && STAMP=${1:?collect STAMP}
LOCAL=/Volumes/m5pro/bench/airdrop/airdrop8-$STAMP; REMOTE=/root/airdrop8-$STAMP; CL=/sys/kernel/debug/centauri
mkdir -p "$LOCAL"; LOG=$LOCAL/run.log
mbp() { timeout 40 "$MBP" "$@"; }
say() { echo "### $(date +%FT%T) $*" | tee -a "$LOG"; }

# step LABEL CMD: on the Mac under timeout 8, logged on both sides; stops the run at a failure.
step() {
  local label=$1; shift
  say "[$label] $*"
  mbp "cd /root; { echo '### [$label] $*'; timeout 8 $*; echo \"rc=\$?\"; } 2>&1 | tee -a $REMOTE/run.log" < /dev/null 2>&1 | tee -a "$LOG"
  local rc=${PIPESTATUS[0]}
  if ((rc != 0)) || tail -4 "$LOG" | grep -q -E '^rc=[1-9]|result -[0-9]|firmware status [1-9]'; then
    say "[$label] FAILED (ssh rc=$rc): stopping"
    finish; disarm; exit 1
  fi
}

# The end: everything the kernel kept, read once (memory only: no N1 access).
finish() {
  say "[finish] collecting"
  mbp "mkdir -p $REMOTE/halt; for f in halt_info halt_crashlog halt_scratch; do cat $CL/\$f > $REMOTE/halt/\$f 2>/dev/null; done
       D=\$(ls -d /sys/kernel/debug/ieee80211/phy*/ 2>/dev/null | tail -1); for f in aci_events aci_frames; do cat \$D\$f > $REMOTE/\$f 2>/dev/null; done
       journalctl -k -b --no-pager > $REMOTE/kernel.log; sync; ls -la $REMOTE $REMOTE/halt" < /dev/null 2>&1 | tee -a "$LOG"
  mbp "tar -C /root -cf - airdrop8-$STAMP" < /dev/null 2>/dev/null | tar -C "$LOCAL" -xf - 2>/dev/null
  if [[ -s $LOCAL/airdrop8-$STAMP/halt/halt_info ]]; then
    say "[finish] crash logs: decoding"
    cat "$LOCAL/airdrop8-$STAMP/halt/halt_info" | tee -a "$LOG"
    python3 -I "$AIR/n1-crashlog.py" "$LOCAL/airdrop8-$STAMP/halt" "$FTAB" > "$LOCAL/decoded.txt" 2>&1
    head -80 "$LOCAL/decoded.txt" | tee -a "$LOG"
  fi
}

disarm() {
  mbp "python3 /root/aci-probe.py disable 2>/dev/null; systemctl stop airdrop8-watchdog 2>/dev/null
       echo aci_debug=\$(cat /sys/module/apple_centauri_t6050/parameters/aci_debug) watchdog=\$(systemctl is-active airdrop8-watchdog)" < /dev/null 2>&1 | tee -a "$LOG"
  [[ -n ${JPID:-} ]] && kill "$JPID" 2>/dev/null
}

preflight() {
  say "preflight: kernel, cmdline, crash-log DMA on the healthy N1"
  mbp "uname -r; cat /proc/cmdline; ip -br addr show enu1u2u2; ip -br link show wlan0; mkdir -p $REMOTE/preflight
       test -e $CL/crashlog_collect || { echo 'NO crashlog_collect: not the n1-modes kernel'; exit 3; }
       echo crashlog_wdma=\$(cat /sys/module/apple_centauri_t6050/parameters/crashlog_wdma)
       timeout 20 sh -c 'echo 1 > $CL/crashlog_collect'; echo collect_rc=\$?
       for f in halt_info halt_crashlog halt_scratch; do cat $CL/\$f > $REMOTE/preflight/\$f; done; sync
       cat $REMOTE/preflight/halt_info; wc -c $REMOTE/preflight/*
       dmesg | grep -iE 'centauri|dart|N1 ' | tail -8
       iw dev wlan0 link | head -2" < /dev/null 2>&1 | tee -a "$LOG"
  mbp "tar -C /root -cf - airdrop8-$STAMP/preflight" < /dev/null 2>/dev/null | tar -C "$LOCAL" -xf - 2>/dev/null
  if grep -q 'Wi-Fi table: version' "$LOG" && grep -q 'collect_rc=0' "$LOG"; then
    say "preflight: WDMA copied the Wi-Fi crash-log table: OK"
    return 0
  fi
  say "preflight: the WDMA copy did not give a valid Wi-Fi table (see halt_info above)"
  return 1
}

case $OP in
collect) finish; exit 0 ;;
preflight) preflight; exit $? ;;
run) ;;
*) echo "usage: $0 preflight | run [--force] | collect STAMP" >&2; exit 2 ;;
esac

preflight || { ((FORCE)) || { say "stop: no AWDL run without a working crash-log copy (--force runs it anyway)"; exit 1; }; }

# Upload by redirection and check the size (a piped upload once gave 0-byte files).
upload() {
  local src=$1 dst=$2 want got
  want=$(wc -c < "$src" | tr -d ' ')
  mbp "cat > $dst" < "$src"
  got=$(mbp "wc -c < $dst" < /dev/null | tr -d ' \r')
  [[ $got == "$want" ]] || { say "upload of $dst: $got bytes, expected $want: stop"; exit 1; }
  say "uploaded $dst ($got bytes)"
}
upload "$AIR/aci-probe.py" /root/aci-probe.py

# The watchdog (as airdrop-7): reboot only when neither Wi-Fi nor the wire works for 90 s. With n1-recover, a firmware
# halt resets the N1 and Wi-Fi comes back by itself.
mbp "cat > /root/airdrop8-watchdog.sh" <<'EOF'
#!/bin/bash
LOG=$1; GW=$(ip -4 route show default dev wlan0 | awk '{print $3; exit}')
echo "$(date -Is) watchdog armed" >> "$LOG"; last_ok=$(date +%s)
while true; do
  wifi=0 wired=0
  if [ "$(cat /sys/class/net/wlan0/carrier 2>/dev/null)" = 1 ] && ping -c1 -W2 -I wlan0 "$GW" >/dev/null 2>&1; then wifi=1; fi
  if [ "$(cat /sys/class/net/enu1u2u2/carrier 2>/dev/null)" = 1 ] && ip -4 -br addr show enu1u2u2 | grep -q '[0-9]\.'; then wired=1; fi
  now=$(date +%s)
  if [ $wifi = 1 ] || [ $wired = 1 ]; then last_ok=$now
  elif [ $((now - last_ok)) -ge 90 ]; then
    echo "$(date -Is) watchdog: no Wi-Fi and no wire for $((now - last_ok)) s, rebooting" >> "$LOG"; sync; systemctl reboot; exit 0
  fi
  sleep 5
done
EOF
mbp "chmod +x /root/airdrop8-watchdog.sh; touch $REMOTE/run.log; systemctl stop airdrop8-watchdog 2>/dev/null
     systemd-run --unit=airdrop8-watchdog --description='airdrop-8 watchdog (reboot after 90 s without Wi-Fi and wire)' /root/airdrop8-watchdog.sh $REMOTE/watchdog.log
     python3 /root/aci-probe.py enable; echo aci_debug=\$(cat /sys/module/apple_centauri_t6050/parameters/aci_debug)" < /dev/null 2>&1 | tee -a "$LOG"

# The kernel log, live to the Studio: survives a freeze of the Mac (the Mac's own journal may not reach the disk).
"$MBP" "journalctl -k -f -n 0 -o short-monotonic" < /dev/null > "$LOCAL/kernel-live.log" 2>&1 &
JPID=$!
trap 'disarm' EXIT

step version   python3 aci-probe.py version
step defaults  python3 aci-probe.py defaults awdl
step configure python3 aci-probe.py configure 02:00:00:00:00:01
step start     python3 aci-probe.py start --full --seq none --mac 02:00:00:00:00:01
step ifstatus  python3 aci-probe.py ifstatus
step ifconfig  python3 aci-probe.py ifconfig
# 60 s of AWDL with the iPhone's share sheet open. Only the Studio's copy of the kernel log is looked at.
for i in 1 2 3 4 5 6; do
  sleep 10
  say "[watch-$i] kernel log so far:"; tail -4 "$LOCAL/kernel-live.log" | tee -a "$LOG"
  if grep -q -E 'N1 crash logs taken|Wi-Fi firmware halted|lost transport' "$LOCAL/kernel-live.log"; then
    say "[watch-$i] firmware halt seen in the kernel log; waiting 30 s for the crash-log copy and the N1 reset"
    sleep 30; tail -20 "$LOCAL/kernel-live.log" | tee -a "$LOG"
    finish; exit 0
  fi
  mbp "true" < /dev/null || { say "[watch-$i] the Mac does not answer over ssh"; }
done
step links python3 aci-probe.py send 1 0x50002
step stop  python3 aci-probe.py stop
finish
say "done: $LOCAL"
