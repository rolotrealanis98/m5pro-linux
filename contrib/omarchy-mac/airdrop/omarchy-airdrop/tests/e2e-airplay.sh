#!/bin/bash
# SPDX-License-Identifier: MIT
# e2e-airplay.sh - end-to-end AirPlay test: the Mac Studio (macOS, runs this script) mirrors to the MacBook (Linux,
# `omarchy-airdrop airplay`), and proves the stream went over AWDL (awdl0 on both ends), not the LAN.
#
#   tests/e2e-airplay.sh start [awdl|both]   take MBP-LOCK, MacBook: AirPlay on (awdl: UxPlay's LAN records off, so a
#                                             sender can only reach it over AWDL; both: LAN too), debug log + UxPlay's
#                                             -FPSdata for the run; Studio: tcpdump on awdl0 and en0 (AirPlay ports),
#                                             display kept awake
#   tests/e2e-airplay.sh mirror               Studio: Control Center > Screen Mirroring > "m5pro Linux" through
#                                             accessibility (needs an unlocked Studio session); types the pairing code
#                                             the MacBook shows (from its state) into the Studio's code prompt
#   tests/e2e-airplay.sh watch [SECS]         every 2 s: the MacBook's AirPlay status (senders and the interface they
#                                             came on), UxPlay's FPS lines; then a MacBook screenshot (grim) into OUT
#   tests/e2e-airplay.sh latency [N]          glass-to-glass latency, photo-free: open tools/clock.html on the Studio
#                                             (a millisecond clock) while mirroring; N MacBook screenshots, each with
#                                             the MacBook's capture time on the Studio's clock (ssh offset); read the
#                                             clock in each shot: latency = capture time - the time shown
#   tests/e2e-airplay.sh unmirror             Studio: Screen Mirroring > "m5pro Linux" again (stops mirroring)
#   tests/e2e-airplay.sh stop                 MacBook: AirPlay off, test settings removed, daemon restarted; Studio:
#                                             captures stopped, bytes per interface summed; MBP-LOCK released
#
# Needs: MBP (ssh wrapper to root on the MacBook), HELPERS/axpress (airdrop-13: find/press an AX element by text),
# AX/axextras or MBPRESS (press a menu bar extra; on macOS 27.3 Control Center's lives in MenuBarAgent), cliclick (types the code), passwordless sudo for tcpdump. Writes to OUT.
set -uo pipefail
MBP=${MBP:-/Volumes/m5pro/bench/airdrop/tools/mbp}
HELPERS=${HELPERS:-/Volumes/m5pro/bench/airdrop/airdrop13-20261206}
AX=${AX:-/Volumes/m5pro/bench/airdrop/airplay20-20261207/tools}
LOCK=${LOCK:-/Volumes/m5pro/bench/airdrop/integration/MBP-LOCK}
OUT=${OUT:-/Volumes/m5pro/bench/airdrop/integration/e2e-$(date +%Y%m%d)}
LINUX_NAME=${LINUX_NAME:-m5pro Linux}
MBPRESS=${MBPRESS:-/Volumes/m5pro/bench/airdrop/airplay21-20261207/tools/mbpress}   # press a MenuBarAgent extra
HOLDER=${HOLDER:-e2e-airplay.sh}                  # MBP-LOCK holder: never taken over from another holder
PIN=${PIN:-}                                      # start: airplay_pin for the run (off | random | 4 digits; empty: the config's)
DEL="/^# >>> e2e-airplay/,/^# <<< e2e-airplay/d"   # the test settings block in /etc/omarchy-airdrop.conf
OP=${1:-}
mkdir -p "$OUT"
mbp() { timeout 120 "$MBP" "$@"; }
log() { echo "$(date +%T) $*" | tee -a "$OUT/airplay-e2e.log"; }

case $OP in
start)
  MODE=${2:-awdl}
  if [ -e "$LOCK" ] && ! grep -qxF "holder: $HOLDER" "$LOCK"; then echo "MBP-LOCK held:"; cat "$LOCK"; exit 1; fi
  if [ ! -e "$LOCK" ]; then
    (set -C; printf 'holder: %s\npurpose: e2e-airplay.sh mirroring test (%s)\nsince: %s\nmax: 20 min\n' \
      "$HOLDER" "$MODE" "$(date +%Y-%m-%dT%H:%M:%S%z)" > "$LOCK") 2>/dev/null || { echo "MBP-LOCK taken meanwhile"; exit 1; }
    touch "$OUT/.airplay-lock-ours"
  fi
  st=$(mbp 'jq -c "{mode,busy}" /run/omarchy-airdrop/state.json')
  case $st in *'"mode":"off"'*'"busy":null'*) ;; *) log "MacBook busy ($st): not restarting the daemon"; exit 1;; esac
  lan=yes; [ "$MODE" = awdl ] && lan=no
  pinline=; [ -n "$PIN" ] && pinline="airplay_pin=$PIN\\n"
  mbp "sed -i '$DEL' /etc/omarchy-airdrop.conf; printf '# >>> e2e-airplay (test settings, removed by e2e-airplay.sh stop)\nairplay_lan=$lan\n${pinline}airplay_args=-FPSdata\nlog_level=debug\n# <<< e2e-airplay\n' >> /etc/omarchy-airdrop.conf; systemctl restart omarchy-airdropd; sleep 2; omarchy-airdrop airplay on --minutes 20" | tee -a "$OUT/airplay-e2e.log"
  mbp 'ip -6 -br addr show dev awdl0; omarchy-airdrop airplay status --json | jq -c "{status,awdl,sink,dps_flags}"' \
    | tee -a "$OUT/airplay-e2e.log"
  ts=$(date +%H%M%S)
  sudo tcpdump -i awdl0 -s 128 -w "$OUT/airplay-studio-awdl0-$ts.pcap" 'tcp port 7000 or tcp port 7100 or udp portrange 7000-7001 or udp port 7100 or udp port 5353' >/dev/null 2>&1 &
  echo $! > "$OUT/.airplay-tcpdump-awdl0.pid"
  sudo tcpdump -i en0 -s 128 -w "$OUT/airplay-studio-en0-$ts.pcap" 'tcp port 7000 or tcp port 7100 or udp portrange 7000-7001 or udp port 7100' >/dev/null 2>&1 &
  echo $! > "$OUT/.airplay-tcpdump-en0.pid"
  caffeinate -d -u -t 1200 >/dev/null 2>&1 & echo $! > "$OUT/.airplay-caffeinate.pid"
  log "started ($MODE): captures airplay-studio-{awdl0,en0}-$ts.pcap"
  ;;
mirror)
  "$AX/axextras" ControlCenter "Screen Mirroring" --press >/dev/null 2>&1 || "$AX/axextras" ControlCenter "Control Center" --press \
    >/dev/null 2>&1 || "$MBPRESS" "menuextra.controlcenter" --press >/dev/null   # macOS 27.3: extras live in MenuBarAgent
  sleep 2
  "$HELPERS/axpress" ControlCenter "Screen Mirroring" --press >/dev/null 2>&1 && sleep 2
  "$HELPERS/axpress" ControlCenter "$LINUX_NAME" --press || { log "no '$LINUX_NAME' in Screen Mirroring"; exit 1; }
  log "picked $LINUX_NAME"
  for _ in $(seq 1 20); do
    pin=$(mbp 'jq -r ".airplay.pin // empty" /run/omarchy-airdrop/state.json')
    [ -n "$pin" ] && break; sleep 1
  done
  if [ -n "${pin:-}" ]; then
    log "MacBook asks for code $pin: typing it into the Studio's prompt"
    sleep 1; cliclick "t:$pin" kp:return
  fi
  ;;
watch)
  SECS=${2:-60}; end=$((SECONDS + SECS))
  while [ $SECONDS -lt $end ]; do
    mbp 'omarchy-airdrop airplay status --json | jq -c "{status,peers,client:.client.name,pin}"; journalctl -u omarchy-airdropd --since -2s -o cat | grep -E "uxplay: .*(fps|FPS|connection request|PIN|lost)" | tail -2' | tee -a "$OUT/airplay-e2e.log"
    sleep 2
  done
  shot="$OUT/airplay-mbp-screen-$(date +%H%M%S).png"
  mbp 'sudo -u rolo env XDG_RUNTIME_DIR=/run/user/1001 WAYLAND_DISPLAY=wayland-1 grim -t png -' > "$shot" && log "MacBook screenshot $shot"
  ;;
latency)
  N=${2:-5}; best=
  for _ in 1 2 3 4 5; do         # the MacBook's clock minus the Studio's, from the fastest of 5 round trips
    t0=$(python3 -c 'import time; print(f"{time.time():.6f}")'); r=$(mbp 'date +%s.%N'); t1=$(python3 -c 'import time; print(f"{time.time():.6f}")')
    best=$(python3 -c "import sys; t0,r,t1=$t0,$r,$t1; rtt=t1-t0; b='$best'.split(); print(f'{rtt:.6f} {r-(t0+t1)/2:.6f}' if not b or rtt<float(b[0]) else '$best')")
  done
  log "clock offset MacBook - Studio: ${best#* } s (ssh RTT ${best%% *} s)"
  for i in $(seq 1 "$N"); do
    shot="$OUT/airplay-latency-$(date +%H%M%S)-$i.png"
    t=$(mbp 'a=$(date +%s.%N); sudo -u rolo env XDG_RUNTIME_DIR=/run/user/1001 WAYLAND_DISPLAY=wayland-1 grim -t png /run/airplay-latency.png; b=$(date +%s.%N); echo $a $b')
    mbp 'cat /run/airplay-latency.png; rm -f /run/airplay-latency.png' > "$shot"
    read -r a b <<<"$t"
    log "latency shot $(basename "$shot"): MacBook capture $a-$b = Studio clock $(python3 -c "import datetime; o=${best#* }; m=($a+$b)/2-o; print(datetime.datetime.fromtimestamp(m).strftime('%H:%M:%S.%f')[:-3])")"
    sleep 1
  done
  ;;
unmirror)
  "$AX/axextras" ControlCenter "Screen Mirroring" --press >/dev/null 2>&1 || "$AX/axextras" ControlCenter "Control Center" --press \
    >/dev/null 2>&1 || "$MBPRESS" "menuextra.controlcenter" --press >/dev/null   # macOS 27.3: extras live in MenuBarAgent
  sleep 2
  "$HELPERS/axpress" ControlCenter "Screen Mirroring" --press >/dev/null 2>&1 && sleep 2
  "$HELPERS/axpress" ControlCenter "$LINUX_NAME" --press && log "unpicked $LINUX_NAME"
  ;;
stop)
  mbp "omarchy-airdrop airplay off; sed -i '$DEL' /etc/omarchy-airdrop.conf; systemctl restart omarchy-airdropd" | tee -a "$OUT/airplay-e2e.log"
  for f in "$OUT"/.airplay-tcpdump-*.pid "$OUT/.airplay-caffeinate.pid"; do
    [ -f "$f" ] && { sudo kill "$(cat "$f")" 2>/dev/null || kill "$(cat "$f")" 2>/dev/null; rm -f "$f"; }
  done
  sleep 1
  for p in $(ls -t "$OUT"/airplay-studio-*.pcap 2>/dev/null | head -2); do
    log "$(basename "$p"): $(tcpdump -nr "$p" 'not udp port 5353' 2>/dev/null | wc -l | tr -d ' ') AirPlay packets, $(tcpdump -nr "$p" -q 'not udp port 5353' 2>/dev/null | awk '{s+=$NF} END {print s+0}') payload bytes"
  done
  [ -f "$OUT/.airplay-lock-ours" ] && grep -qxF "holder: $HOLDER" "$LOCK" 2>/dev/null && rm -f "$LOCK"
  rm -f "$OUT/.airplay-lock-ours"
  log "stopped"
  ;;
*) sed -n "3,25p" "$0"; exit 2;;
esac
