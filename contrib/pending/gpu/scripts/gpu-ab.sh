#!/bin/bash
# GPU A/B round runner for the J716s: N rounds of glmark2 terrain with a cooldown before each, charging inhibited, medians at the end.
# Run as root ON the MacBook, after the boot under test is up, on AC. One arm per boot:
#   bash gpu-ab.sh ARM [ROUNDS=4] [SECONDS=60]        ARM = free label (ctl | obs | daily)
# Needs /home/rolo/gpu-ab/power2/load.sh (the gpu-pm harness). Output: /var/tmp/gpu-ab/ARM-<time>/ (rounds.tsv, summary.txt, one .load per round).
# Safety: aborts a round above 100 C (SoC die key), never writes anything but charge_behaviour (restored to its start value on exit).
set -u
ARM=${1:?arm label}; N=${2:-4}; T=${3:-60}
CM=${CHARGE_MODE:-inhibit-charge}   # CHARGE_MODE=auto: leave charging on (the charging arm); rounds that charge then stay valid
OUT=/var/tmp/gpu-ab/$ARM-$(date +%H%M%S); mkdir -p "$OUT"
BAT=/sys/class/power_supply/macsmc-battery; AC=/sys/class/power_supply/macsmc-ac/online
H=$(grep -l -x macsmc_hwmon /sys/class/hwmon/hwmon*/name | head -1 | xargs dirname)
P1=$H/power1_input
tkey() { for l in TCMb Tp00 Tg08; do f=$(grep -l -x $l $H/temp*_label 2>/dev/null | head -1); [ -n "$f" ] && { echo "${f%_label}_input"; return; }; done; }
TF=$(tkey)
temp() { echo $(( $(cat "$TF") / 1000 )); }
[ -r "$P1" ] && [ -n "$TF" ] || { echo "no macsmc hwmon power/temperature: not the J716s?"; exit 2; }
[ "$(cat $AC)" = 1 ] || { echo "AC is not online: plug the charger first"; exit 2; }
CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour)
restore() { echo "${CB0:-auto}" > $BAT/charge_behaviour 2>/dev/null; }
trap restore EXIT
echo $CM > $BAT/charge_behaviour 2>/dev/null || echo "WARNING: could not inhibit charging; rounds are recorded with their battery status"
{
  echo "arm=$ARM kernel=$(uname -r) rounds=$N seconds=$T"
  echo "cmdline_aurora=$(tr ' ' '\n' < /proc/cmdline | grep -E '^(aurora|clpc|appledrm)\.' | tr '\n' ' ')"
  echo "dmesg: $(dmesg | grep -E 'J716s power configuration|controller configuration|pause timeout' | tail -3 | tr '\n' '|')"
  echo "debugfs: $(tail -1 /sys/kernel/debug/aurora-g17/power 2>/dev/null)"
  echo "charge_behaviour_start=$CB0 now=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour) status=$(cat $BAT/status) capacity=$(cat $BAT/capacity)"
} | tee "$OUT/summary.txt"
printf 'round\tscore\tpstr_w_med\tpstr_w_max\ttemp_start_c\ttemp_end_c\tstatus\tvalid\tnote\n' > "$OUT/rounds.tsv"
for ((r = 1; r <= N; r++)); do
  # cooldown: up to 150 s until the die key is at or below 50 C (a hot start skews the second arm)
  for ((w = 0; w < 150; w += 5)); do [ "$(temp)" -le 50 ] && break; sleep 5; done
  t0=$(temp); st=$(cat $BAT/status); note=""
  [ "$st" = Charging ] && { note="charging at start"; }
  : > "$OUT/p$r.txt"; hot=0
  ( while :; do echo $(( $(cat $P1) / 1000 )) >> "$OUT/p$r.txt"; sleep 1; done ) & SP=$!
  bash /home/rolo/gpu-ab/power2/load.sh glmark-terrain "$OUT/r$r.load" "$T" &
  LP=$!
  while kill -0 $LP 2>/dev/null; do
    if [ "$(temp)" -ge 100 ]; then hot=1; pkill -f '^glmark2-es2-wayland --size 800x600'; note="${note} aborted at $(temp) C"; break; fi
    sleep 2
  done
  wait $LP 2>/dev/null; kill $SP 2>/dev/null; wait $SP 2>/dev/null
  t1=$(temp); [ "$(cat $BAT/status)" = Charging ] && note="${note} charging during round"
  score=$(sed -n 's/.*glmark2 Score: *\([0-9]*\).*/\1/p' "$OUT/r$r.load" | tail -1)
  valid=1; { [ -z "$score" ] || [ $hot = 1 ] || { [ "$CM" != auto ] && [ -n "$(echo "$note" | grep -i charging)" ]; }; } && valid=0
  python3 -I - "$OUT/p$r.txt" "$r" "${score:-NA}" "$t0" "$t1" "$st" "$valid" "$note" >> "$OUT/rounds.tsv" <<'PY'
import statistics, sys
p = [int(x) for x in open(sys.argv[1]).read().split() if x.isdigit()]
print("\t".join([sys.argv[2], sys.argv[3], f"{statistics.median(p)/1000:.2f}" if p else "NA", f"{max(p)/1000:.2f}" if p else "NA",
                 sys.argv[4], sys.argv[5], sys.argv[6], sys.argv[7], sys.argv[8].strip()]))
PY
  tail -1 "$OUT/rounds.tsv"
done
python3 -I - "$OUT/rounds.tsv" <<'PY' | tee -a "$OUT/summary.txt"
import statistics, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1])][1:]
ok = [r for r in rows if r[7] == "1"]
sc = [int(r[1]) for r in ok]; pw = [float(r[2]) for r in ok if r[2] != "NA"]
print(f"rounds {len(rows)} valid {len(ok)}")
if sc:
    spread = (max(sc) - min(sc)) / statistics.median(sc) * 100
    print(f"glmark terrain median {statistics.median(sc)} mean {statistics.mean(sc):.1f} min {min(sc)} max {max(sc)} spread {spread:.1f} %")
    print(f"load system power median of round medians {statistics.median(pw):.2f} W")
    print("temp start/end (C): " + " ".join(f"{r[4]}/{r[5]}" for r in ok))
PY
dmesg | grep -i -E 'aurora|g17|asahi' | grep -i -E 'fault|recover|timed out|timeout|in-fence' | grep -v m5_pause_timeout | tail -5 | sed 's/^/GPU-ERR: /' | tee -a "$OUT/summary.txt"
echo "results in $OUT (copy it off; charge behaviour restored to ${CB0:-auto})"
