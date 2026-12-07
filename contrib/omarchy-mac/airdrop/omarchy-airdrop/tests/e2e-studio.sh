#!/bin/bash
# SPDX-License-Identifier: MIT
# e2e-studio.sh - end-to-end AirDrop test between the Mac Studio (macOS, runs this script) and the MacBook (Linux,
# omarchy-airdrop installed). Only our own random test files move; each is checked by sha256 and deleted on both sides.
#
#   tests/e2e-studio.sh recv N [mako|cli] [WAIT] [KIND]   Studio -> MacBook: the Studio's share picker sends a file;
#                                             the MacBook accepts through the mako notification's default action (what
#                                             a click does) or the CLI (`omarchy-airdrop accept`), WAIT s (default 0)
#                                             after the prompt appeared (the ask must stay pending meanwhile). KIND:
#                                             text (400 KB, default) | 1k | 5m (text) | photo (2.3 MB noise JPEG:
#                                             incompressible, stored records) | folder (text, 1 MB random, empty file,
#                                             a subfolder; compared by a sha256 of its file list). Fails also when the
#                                             daemon answered /Upload more than 2 s after the last data (airdrop-18)
#   tests/e2e-studio.sh recv-cancel N         Studio -> MacBook, then Cancel on the Studio (its picker's "Waiting…"
#                                             button) while the MacBook prompt is pending: the prompt must go away,
#                                             pending_asks empty, transfer cancelled, a late accept refused, no file
#   tests/e2e-studio.sh recv-stop N off|suspend [BYTES]   Studio -> MacBook of BYTES (default 300 MB, random: stored
#                                             dvzip records), accepted; once a fifth has arrived the receive window is
#                                             ended: `off` (as at the end of the window: the upload must finish, AWDL up
#                                             until then) or `suspend` (the sleep hook: the upload must be cut at once).
#                                             300 MB: with the kernel's 149/80 MHz AWDL sequence (airdrop-19) 30 MB is
#                                             over in ~1 s, before the window can end mid-upload
#   tests/e2e-studio.sh send N [BYTES]        MacBook -> Studio: `omarchy-airdrop send`; the Studio's prompt for that
#                                             exact file from "m5pro Linux" is accepted with an accessibility press
#
# Needs on the Studio: passwordless sudo is not needed; MBP (ssh wrapper to root on the MacBook), the airdrop-13
# helpers HELPERS/airdrop-picker (NSSharingService AirDrop picker for one file) and HELPERS/axpress (find/press an AX
# element by text; it presses only when exactly one element matches), AirDrop set to Everyone. The Studio's display is
# kept awake with `caffeinate -d -u` only while the script runs (a macOS receiver drops BLE senders with its screen off).
# Writes logs to OUT. Exit 0 when the sha256 matches.
set -uo pipefail
MBP=${MBP:-/Volumes/m5pro/bench/airdrop/tools/mbp}
HELPERS=${HELPERS:-/Volumes/m5pro/bench/airdrop/airdrop13-20261206}
OUT=${OUT:-/Volumes/m5pro/bench/airdrop/integration/e2e-$(date +%Y%m%d)}
USR=${MBP_USER:-rolo}
STUDIO_NAME=${STUDIO_NAME:-Rolando’s Mac Studio M2}
LINUX_NAME=${LINUX_NAME:-m5pro Linux}
OP=${1:-}; N=${2:-1}
mkdir -p "$OUT"
mbp() { timeout 300 "$MBP" "$@"; }
caffeinate -d -u -t 600 >/dev/null 2>&1 & CAF=$!
trap 'kill $CAF 2>/dev/null; pkill -f "$HELPERS/airdrop-picker" 2>/dev/null' EXIT

case $OP in
recv)
  HOW=${3:-mako}; WAIT=${4:-0}; KIND=${5:-text}
  case $KIND in
    text) F=studio-to-mbp-r$N.txt; head -c 300000 /dev/urandom | base64 > ~/Downloads/$F ;;
    1k) F=studio-to-mbp-r$N-1k.txt; head -c 768 /dev/urandom | base64 > ~/Downloads/$F ;;
    5m) F=studio-to-mbp-r$N-5m.txt; head -c 3800000 /dev/urandom | base64 > ~/Downloads/$F ;;
    photo) F=studio-to-mbp-r$N-photo.jpg
      python3 -I -c 'import os, struct, sys
w, h = 1600, 1200; row = w * 3; pad = (-row) % 4
data = b"".join(os.urandom(row) + b"\0" * pad for _ in range(h))
sys.stdout.buffer.write(b"BM" + struct.pack("<IHHI", 54 + len(data), 0, 0, 54) +
                        struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(data), 2835, 2835, 0, 0) + data)' \
        > ~/Downloads/$F.bmp
      sips -s format jpeg -s formatOptions 90 ~/Downloads/$F.bmp --out ~/Downloads/$F >/dev/null; rm -f ~/Downloads/$F.bmp ;;
    folder) F=studio-to-mbp-r$N-folder; mkdir -p ~/Downloads/$F/sub
      head -c 3000 /dev/urandom | base64 > ~/Downloads/$F/notes.txt
      head -c 1000000 /dev/urandom > ~/Downloads/$F/sub/data.bin; : > ~/Downloads/$F/sub/empty ;;
    *) echo "unknown kind $KIND"; exit 2 ;;
  esac
  # a file's sha256, or for a folder the sha256 of its files' sha256 list (same format from shasum and sha256sum)
  if [ -d ~/Downloads/$F ]; then
    want=$(cd ~/Downloads && find "$F" -type f | LC_ALL=C sort | xargs shasum -a 256 | shasum -a 256 | cut -d' ' -f1)
  else want=$(shasum -a 256 ~/Downloads/$F | cut -d' ' -f1); fi
  mbp "sudo -u $USR omarchy-airdrop receive on >/dev/null"
  ("$HELPERS/airdrop-picker" ~/Downloads/$F 200 > "$OUT/picker-r$N.out" 2>&1 &)
  for _ in $(seq 1 15); do sleep 3; "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" 2>/dev/null | grep -q '^0:' && break; done
  echo "r$N press $(date +%s.%N)" >> "$OUT/press-times.txt"   # for the ask latency (airdrop-17)
  "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" --press >/dev/null || { echo "r$N: $LINUX_NAME not in the picker"; rm -rf ~/Downloads/$F; exit 1; }
  got=$(mbp "for i in \$(seq 1 20); do sleep 1; jq -e '.pending_asks|length>0' /run/omarchy-airdrop/state.json >/dev/null && break; done
    sleep $WAIT; jq -e '.pending_asks|length>0' /run/omarchy-airdrop/state.json >/dev/null || echo 'ask gone while waiting' >&2
    if [ $HOW = mako ]; then
      id=\$(sudo -u $USR XDG_RUNTIME_DIR=/run/user/\$(id -u $USR) makoctl list -j | jq -r '[.[]|select(.body|test(\"wants to send\"))][0].id')
      sudo -u $USR XDG_RUNTIME_DIR=/run/user/\$(id -u $USR) makoctl invoke -n \$id default
    else sudo -u $USR omarchy-airdrop accept; fi
    for i in \$(seq 1 45); do sleep 1; jq -e '.transfers[0].state==\"done\" or .transfers[0].state==\"failed\"' /run/omarchy-airdrop/state.json >/dev/null && break; done
    jq -r '.transfers[0].state' /run/omarchy-airdrop/state.json
    d=\$(getent passwd $USR | cut -d: -f6)/Downloads; f=\$d/$F
    if [ -d \$f ]; then (cd \$d && find $F -type f | LC_ALL=C sort | xargs sha256sum | sha256sum | cut -d' ' -f1)
    else sha256sum \$f 2>/dev/null | cut -d' ' -f1; fi; rm -rf \$f
    journalctl -u omarchy-airdropd -n 200 -o cat --no-pager | sed -n 's/.*answered \\([0-9.]*\\) s after the last data (body end: \\(.*\\))\$/\\1 \\2/p' | tail -1")
  rm -rf ~/Downloads/$F
  state=$(sed -n 1p <<<"$got"); sha=$(sed -n 2p <<<"$got"); ans=$(sed -n 3p <<<"$got")
  secs=${ans%% *}; [ -n "$ans" ] || ans="? (no answer line)"
  if [ "$sha" = "$want" ] && awk -v s="${secs:-0}" 'BEGIN { exit !(s <= 2) }'; then
    echo "r$N ($HOW, $KIND): PASS ($state) sha256 $want; /Upload answered ${ans/ / s after the last data, body end: }"; exit 0
  fi
  echo "r$N ($HOW, $KIND): FAIL state=$state sha=$sha want=$want answer=$ans"; exit 1 ;;
recv-cancel)
  F=studio-to-mbp-c$N.txt
  head -c 300000 /dev/urandom | base64 > ~/Downloads/$F
  mbp "sudo -u $USR omarchy-airdrop receive on >/dev/null"
  ("$HELPERS/airdrop-picker" ~/Downloads/$F 200 > "$OUT/picker-c$N.out" 2>&1 &)
  for _ in $(seq 1 15); do sleep 3; "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" 2>/dev/null | grep -q '^0:' && break; done
  echo "c$N press $(date +%s.%N)" >> "$OUT/press-times.txt"   # for the ask latency (airdrop-17)
  "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" --press >/dev/null || { echo "c$N: $LINUX_NAME not in the picker"; rm -f ~/Downloads/$F; exit 1; }
  MAKO="sudo -u $USR XDG_RUNTIME_DIR=/run/user/\$(id -u $USR) makoctl list -j | jq '[.[]|select(.body|test(\"wants to send\"))]|length'"
  ask=$(mbp "for i in \$(seq 1 20); do sleep 1; jq -e '.pending_asks|length>0' /run/omarchy-airdrop/state.json >/dev/null && break; done
    sleep 1; echo \$(jq -r '.pending_asks[0].id' /run/omarchy-airdrop/state.json) \$($MAKO)")
  set -- $ask
  [ "${1:-null}" != null ] && [ "${2:-0}" -ge 1 ] || { echo "c$N: no prompt on the MacBook ($ask)"; rm -f ~/Downloads/$F; exit 1; }
  # Cancel: in the picker, the target's button reads "<name>, Waiting…" while the request is out; pressing it cancels
  "$HELPERS/axpress" airdrop-picker "$LINUX_NAME, Waiting" --press >/dev/null || { echo "c$N: no Waiting button"; exit 1; }
  got=$(mbp "bash -s $1 $F $USR" <<'EOS'
    t0=$(date +%s%N); for i in $(seq 1 100); do jq -e '.pending_asks|length==0' /run/omarchy-airdrop/state.json >/dev/null && break; sleep 0.2; done
    secs=$(( ($(date +%s%N) - t0) / 100000000 )); secs=$((secs / 10)).$((secs % 10))
    sleep 1; left=$(sudo -u $3 XDG_RUNTIME_DIR=/run/user/$(id -u $3) makoctl list -j | jq '[.[]|select(.body|test("wants to send"))]|length')
    echo $secs $(jq -r '.transfers[0].state' /run/omarchy-airdrop/state.json) $left \
      $(sudo -u $3 omarchy-airdrop accept $1 2>&1 | tr ' ' _) $(ls "$(getent passwd $3 | cut -d: -f6)/Downloads/$2" 2>/dev/null | wc -l)
EOS
)
  rm -f ~/Downloads/$F; mbp "rm -f \$(getent passwd $USR | cut -d: -f6)/Downloads/$F"
  set -- $got
  echo "c$N: ask $(echo $ask | cut -d' ' -f1) gone ${1}s after Cancel, transfer ${2}, prompts left ${3}, late accept: ${4}, files saved ${5}"
  [ "$2" = cancelled ] && [ "$3" = 0 ] && [ "$5" = 0 ] && case $4 in *cancelled_by_the_sender*) true;; *) false;; esac &&
    { echo "c$N: PASS"; exit 0; }
  echo "c$N: FAIL"; exit 1 ;;
recv-stop)
  HOW=${3:-off}; BYTES=${4:-300000000}; F=studio-to-mbp-w$N.bin
  head -c "$BYTES" /dev/urandom > ~/Downloads/$F; want=$(shasum -a 256 ~/Downloads/$F | cut -d' ' -f1)
  got=""
  for try in 1 2 3; do       # the Studio's first connection sometimes never arrives (AWDL unicast, see airdrop-16)
    mbp "sudo -u $USR omarchy-airdrop receive off >/dev/null; sudo -u $USR omarchy-airdrop receive on >/dev/null"
    ("$HELPERS/airdrop-picker" ~/Downloads/$F 300 > "$OUT/picker-w$N.out" 2>&1 &)
    for _ in $(seq 1 15); do sleep 3; "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" 2>/dev/null | grep -q '^0:' && break; done
    "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" --press >/dev/null
    got=$(mbp "for i in \$(seq 1 60); do sleep 0.5; jq -e '.pending_asks|length>0' /run/omarchy-airdrop/state.json >/dev/null && { sudo -u $USR omarchy-airdrop accept >/dev/null; echo asked; break; }; done")
    [ "$got" = asked ] && break
    pkill -f "$HELPERS/airdrop-picker"; sleep 2
  done
  [ "$got" = asked ] || { echo "w$N: no ask reached the MacBook in 3 tries"; rm -f ~/Downloads/$F; exit 1; }
  res=$(mbp "bash -s $HOW $F $USR $BYTES" <<'EOS'
    st() { jq -r "$1" /run/omarchy-airdrop/state.json; }
    for i in $(seq 1 600); do sleep 0.2; [ "$(st '.transfers[0].progress.sent // 0')" -gt $(($4 / 5)) ] && break
      case $(st '.transfers[0].state') in (done|failed|cancelled|declined) break;; esac; done
    at=$(st '.transfers[0].progress.sent // 0'); t0=$(date +%s)
    if [ $1 = off ]; then sudo -u $3 omarchy-airdrop receive off >/dev/null; else systemctl start omarchy-airdrop-sleep.service; fi
    m=$(st .mode); a=$(st .awdl)
    for i in $(seq 1 900); do sleep 0.2; case $(st '.transfers[0].state') in (done|failed|cancelled|declined) break;; esac; done
    sleep 3
    f="$(getent passwd $3 | cut -d: -f6)/Downloads/$2"
    sha=$(sha256sum "$f" 2>/dev/null | cut -d' ' -f1)
    echo "$at $m $a $(st '.transfers[0].state') $(( $(date +%s) - t0 )) $(st .awdl) $(ss -tnp 'sport = :8771' | grep -c omarchy-airdrop) ${sha:--} $(ls -A "$(dirname "$f")" | grep -c '^\.omarchy-airdrop-')"
    rm -f "$f"
EOS
)
  rm -f ~/Downloads/$F; pkill -f "$HELPERS/airdrop-picker"
  set -- $res
  echo "w$N ($HOW): stopped at $1 bytes; right after: mode $2, awdl $3; transfer $4 ${5}s later; then awdl $6, $7 connections still open in the daemon, staging dirs $9"
  if [ "$HOW" = off ]; then
    [ "$4" = done ] && [ "$8" = "$want" ] && [ "$3" = up ] && [ "$6" = down ] && [ "$7" = 0 ] && { echo "w$N: PASS sha256 $want"; exit 0; }
  else
    [ "$4" = failed ] && [ "$8" = - ] && [ "$3" = down ] && [ "$7" = 0 ] && [ "$9" = 0 ] && { echo "w$N: PASS (cut, nothing saved)"; exit 0; }
  fi
  echo "w$N: FAIL ($res; want $want)"; exit 1 ;;
send)
  BYTES=${3:-2000000}; F=mbp-to-studio-s$N.bin
  want=$(mbp "sudo -u $USR sh -c 'head -c $BYTES /dev/urandom > ~$USR/Downloads/$F'; sha256sum ~$USR/Downloads/$F | cut -d' ' -f1")
  (mbp "sudo -u $USR omarchy-airdrop send ~$USR/Downloads/$F --to '$STUDIO_NAME' --json" > "$OUT/send-s$N.log" 2>&1 &)
  for _ in $(seq 1 30); do
    sleep 3; "$HELPERS/axpress" MenuBarAgent "$LINUX_NAME would like to share “${F}”" 2>/dev/null | grep -q '^0:' && break
  done
  "$HELPERS/axpress" MenuBarAgent "$LINUX_NAME would like to share “${F}”" | grep -q '^0:' &&
    [ "$("$HELPERS/axpress" MenuBarAgent "would like to share" | grep -c '^[0-9]')" = 1 ] &&
    "$HELPERS/axpress" MenuBarAgent accept --press >/dev/null || echo "s$N: no single prompt for $F (not pressing)"
  for _ in $(seq 1 120); do sleep 2; grep -q '"ok"' "$OUT/send-s$N.log" && break; done
  sha=$(shasum -a 256 ~/Downloads/$F 2>/dev/null | cut -d' ' -f1)
  rm -f ~/Downloads/$F; mbp "rm -f ~$USR/Downloads/$F"
  if [ -n "$want" ] && [ "$sha" = "$want" ]; then echo "s$N: PASS sha256 $want ($(tail -1 "$OUT/send-s$N.log" | cut -c1-80))"; exit 0; fi
  echo "s$N: FAIL sha=$sha want=$want; $(tail -1 "$OUT/send-s$N.log" | cut -c1-200)"; exit 1 ;;
*) sed -n 2,18p "$0"; exit 2 ;;
esac
