#!/bin/bash
# GPU power-SAVING probe for the J716s: idle and light paced loads, panel on and panel at brightness 0, with the GPU powered share.
# Run as root ON the MacBook after the boot under test is up, on AC, charging inhibited. Nothing else running.
#   bash gpu-save.sh ARM          (ARM = free label: g-ctl | standby100 | standby20000 | daily ...)
# Needs /home/rolo/gpu-pm/gpu-pm-measure.py and /home/rolo/gpu-ab/power2/load.sh. About 6 min.
# Writes charge_behaviour and the backlight, restores both on exit. Reads debugfs only through gpu-pm-measure (the named files).
set -u
ARM=${1:?arm label}; OUT=/var/tmp/gpu-save/$ARM-$(date +%H%M%S); mkdir -p "$OUT"
BAT=/sys/class/power_supply/macsmc-battery; BL=$(ls -d /sys/class/backlight/*/ | head -1)
[ "$(cat /sys/class/power_supply/macsmc-ac/online)" = 1 ] || { echo "AC is not online"; exit 2; }
CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour); B0=$(cat ${BL}brightness)
restore() { [ -n "${LE0:-}" ] && echo "$LE0" > /sys/class/drm/card0/device/light_effort 2>/dev/null; echo "${CB0:-auto}" > $BAT/charge_behaviour 2>/dev/null; echo "$B0" > ${BL}brightness 2>/dev/null; }
trap restore EXIT
echo inhibit-charge > $BAT/charge_behaviour
{ echo "arm=$ARM kernel=$(uname -r) status=$(cat $BAT/status) brightness=$B0"
  echo "cmdline_aurora=$(tr ' ' '\n' < /proc/cmdline | grep -E '^(aurora|clpc|appledrm)\.' | tr '\n' ' ')"
  echo "dmesg: $(dmesg | grep -E 'idle standby|pause timeout|power configuration' | tail -3 | tr '\n' '|')"; } | tee "$OUT/summary.txt"
sleep 20   # let the start-up GPU use settle
cd /home/rolo/gpu-pm
timeout 400 python3 -I gpu-pm-measure.py panel-on $OUT/panel-on --idle 60 --loads paced-finish:40,paced-flush:40 > $OUT/panel-on.out 2>&1
# light effort (runtime knob of the daily): quiet GPU work a thread waits for runs at 25 % firmware effort; restored to 0 (full) after
LE=/sys/class/drm/card0/device/light_effort
if [ -w $LE ]; then
  LE0=$(cat $LE); echo 16384 > $LE
  timeout 200 python3 -I gpu-pm-measure.py light25 $OUT/light25 --idle 0 --loads paced-finish:40,paced-flush:40 > $OUT/light25.out 2>&1
  echo "$LE0" > $LE
fi
echo 0 > ${BL}brightness; sleep 5
timeout 200 python3 -I gpu-pm-measure.py panel-0 $OUT/panel-0 --idle 60 --loads none > $OUT/panel-0.out 2>&1
echo "$B0" > ${BL}brightness
python3 -I - $OUT <<'PY' | tee -a "$OUT/summary.txt"
import json, sys, glob
for lab in ("panel-on", "light25", "panel-0"):
    for f in glob.glob(f"{sys.argv[1]}/{lab}/{lab}-summary.json"):
        s = json.load(open(f))
        for p in s["phases"]:
            print(f"{lab:9s} {p['phase']:14s} PSTR median {p['pstr_w_median']} W  heat {p.get('heat_w_avg')} W  gpu_powered_share {p.get('gpu_powered_share')}  fw_gpu_W_when_powered {p.get('gpu_fw_w_mean_when_powered')}  limiter_max {p.get('limiter_mask_max')}")
        print(f"{lab:9s} faults: {s.get('faults')}")
PY
echo "results in $OUT; charge and brightness restored"
