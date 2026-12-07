#!/bin/bash
# SPDX-License-Identifier: MIT
# e2e-speed.sh - AirDrop throughput between the Mac Studio (macOS, runs this script) and the MacBook (Linux,
# omarchy-airdrop installed), airdrop-19. Only our own random test files move; each is checked by sha256 and deleted on
# both sides. Needs what tests/e2e-studio.sh needs (MBP, HELPERS).
#   tests/e2e-speed.sh recv N [BYTES]         Studio -> MacBook (default 30 MB random), accepted with `omarchy-airdrop
#                                             accept`; rate = TotalBytes / the daemon's "/Upload from" -> "saved" time
#   tests/e2e-speed.sh send N [BYTES] [text]  MacBook -> Studio (random, or base64 text: compressible), the Studio's
#                                             prompt accepted by an accessibility press; rate = payload sent per second
#                                             from 10 % of it to the last data (sharingd reads ahead of the accept at
#                                             ~0.5 MB/s, so the press time does not count)
set -uo pipefail
MBP=${MBP:-/Volumes/m5pro/bench/airdrop/tools/mbp}
HELPERS=${HELPERS:-/Volumes/m5pro/bench/airdrop/airdrop13-20261206}; OUT=${OUT:-/Volumes/m5pro/bench/airdrop/integration/e2e-$(date +%Y%m%d)}; mkdir -p "$OUT"
USR=rolo; LINUX_NAME="m5pro Linux"; STUDIO_NAME="Rolando’s Mac Studio M2"
OP=${1:-}; N=${2:-1}; BYTES=${3:-30000000}
mbp() { timeout 300 "$MBP" "$@"; }
caffeinate -d -u -t 600 >/dev/null 2>&1 & CAF=$!
trap 'kill $CAF 2>/dev/null; pkill -f "$HELPERS/airdrop-picker" 2>/dev/null' EXIT
case $OP in
recv)
  F=studio-to-mbp-sp$N.bin; head -c "$BYTES" /dev/urandom > ~/Downloads/$F; want=$(shasum -a 256 ~/Downloads/$F | cut -d' ' -f1)
  mbp "sudo -u $USR omarchy-airdrop receive on >/dev/null"
  ("$HELPERS/airdrop-picker" ~/Downloads/$F 300 > "$OUT/picker-sp$N.out" 2>&1 &)
  for _ in $(seq 1 15); do sleep 3; "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" 2>/dev/null | grep -q '^0:' && break; done
  "$HELPERS/axpress" airdrop-picker "$LINUX_NAME" --press >/dev/null || { echo "sp$N: not in the picker"; rm -f ~/Downloads/$F; exit 1; }
  got=$(mbp "for i in \$(seq 1 60); do sleep 0.5; jq -e '.pending_asks|length>0' /run/omarchy-airdrop/state.json >/dev/null && break; done
    sudo -u $USR omarchy-airdrop accept >/dev/null
    for i in \$(seq 1 600); do sleep 0.5; jq -e '.transfers[0].state==\"done\" or .transfers[0].state==\"failed\"' /run/omarchy-airdrop/state.json >/dev/null && break; done
    jq -r '.transfers[0].state' /run/omarchy-airdrop/state.json
    f=\$(getent passwd $USR | cut -d: -f6)/Downloads/$F; sha256sum \$f 2>/dev/null | cut -d' ' -f1; rm -f \$f
    journalctl -u omarchy-airdropd -n 60 -o short-unix --no-pager | grep -E '/Upload .* from |/Upload .*: saved' | tail -2 | cut -d' ' -f1 | tr '\n' ' '")
  rm -f ~/Downloads/$F; pkill -f "$HELPERS/airdrop-picker"
  state=$(sed -n 1p <<<"$got"); sha=$(sed -n 2p <<<"$got"); set -- $(sed -n 3p <<<"$got")
  rate=$(awk -v a="${1:-0}" -v b="${2:-0}" -v n="$BYTES" 'BEGIN { d = b - a; if (d > 0) printf "%.2f MB/s (%.1f s)", n / d / 1e6, d; else print "?" }')
  [ "$sha" = "$want" ] && { echo "sp$N recv $BYTES: PASS $rate"; exit 0; }
  echo "sp$N recv $BYTES: FAIL state=$state sha=$sha want=$want $rate"; exit 1 ;;
send)
  F=mbp-to-studio-sp$N.bin
  GEN="head -c $BYTES /dev/urandom"; [ "${4:-}" = text ] && { GEN="head -c $((BYTES * 3 / 4)) /dev/urandom | base64"; F=mbp-to-studio-sp$N.txt; }
  want=$(mbp "sudo -u $USR sh -c '$GEN > ~$USR/Downloads/$F'; sha256sum ~$USR/Downloads/$F | cut -d' ' -f1")
  (mbp "sudo -u $USR omarchy-airdrop send ~$USR/Downloads/$F --to '$STUDIO_NAME' --json | while IFS= read -r l; do echo \"\$(date +%s.%N) \$l\"; done" > "$OUT/send-sp$N.log" 2>&1 &)
  for _ in $(seq 1 30); do sleep 2; "$HELPERS/axpress" MenuBarAgent "$LINUX_NAME would like to share “${F}”" 2>/dev/null | grep -q '^0:' && break; done
  t0=
  if "$HELPERS/axpress" MenuBarAgent "$LINUX_NAME would like to share “${F}”" | grep -q '^0:' &&
     [ "$("$HELPERS/axpress" MenuBarAgent "would like to share" | grep -c '^[0-9]')" = 1 ]; then
    "$HELPERS/axpress" MenuBarAgent accept --press >/dev/null && t0=$(python3 -c 'import time; print(time.time())')
  else echo "sp$N: no single prompt for $F (not pressing)"; fi
  for _ in $(seq 1 1200); do sleep 0.25; grep -q '"ok"' "$OUT/send-sp$N.log" && break; grep -qi '"error"\|failed' "$OUT/send-sp$N.log" && break; done
  t1=$(python3 -c 'import time; print(time.time())'); sleep 2
  sha=$(shasum -a 256 ~/Downloads/$F 2>/dev/null | cut -d' ' -f1)
  rm -f ~/Downloads/$F; mbp "rm -f ~$USR/Downloads/$F"
  # the data rate: from the first progress line with data on to the last one (the sender uploads while the ask is pending)
  rate=$(python3 -c 'import json, sys
ev = []
for l in open(sys.argv[1]):
    t, _, j = l.partition(" ")
    try: d = json.loads(j)
    except ValueError: continue
    # from 10 % of the data on: before the Studio accepts, sharingd reads only ~0.5 MB/s (the prompt is pending)
    # data lines only: "done" comes when the Studio has accepted, which can be after all the data went (it is read ahead)
    if (d.get("event") == "progress" and d.get("phase") in ("ask", "upload")
            and d.get("sent", 0) >= d.get("total", 0) / 10 > 0): ev.append((float(t), d["sent"]))
if len(ev) >= 2 and ev[-1][0] > ev[0][0]:
    print(f"{(ev[-1][1] - ev[0][1]) / (ev[-1][0] - ev[0][0]) / 1e6:.2f} MB/s ({ev[-1][0] - ev[0][0]:.1f} s, {len(ev)} progress lines)")
else: print("?")' "$OUT/send-sp$N.log")
  [ -n "$want" ] && [ "$sha" = "$want" ] && { echo "sp$N send $BYTES: PASS $rate"; exit 0; }
  echo "sp$N send $BYTES: FAIL sha=$sha want=$want $rate; $(tail -1 "$OUT/send-sp$N.log" | cut -c1-200)"; exit 1 ;;
*) sed -n 3,11p "$0"; exit 2 ;;
esac
