#!/bin/bash
# Charging-state A/B for the J716s GPU operating point (gpu-power-2b, lever 1). Root, ON the MacBook, AC plugged.
#   charge-ab.sh OUTDIR [ROUNDS=2] [ARMS="inhibit charge discharge"]
# One boot, interleaved arms per round:
#   inhibit   = AC, charge_behaviour inhibit-charge      (battery "Not charging", system on the adapter)
#   charge    = AC, charge_control_end_threshold 100     (battery "Charging")
#   discharge = AC, charge_behaviour force-discharge     (battery "Discharging": the system runs from the battery)
# Per arm: settle 20 s, cool the SoC die (TCMb) to <= 55 C (max 300 s), record the start conditions
# (supply state, battery W, adapter limit, brightness, TCMb, platform profile), snapshot the SMC P* keys,
# then gpu-pm-measure.py (idle 20 s, paced-heavy 30 s, paced-finish 30 s, glmark-terrain 40 s; gpubench in round 1).
# Writes only charge_behaviour and charge_control_end_threshold; both are restored on exit (trap).
# Aborts if the battery falls below 40 % (discharge arm) or TCMb passes 100 C at an arm start.
set -u
OUT=${1:?outdir}; ROUNDS=${2:-2}; ARMS=${3:-inhibit charge discharge}
D=$(cd "$(dirname "$0")" && pwd)
BAT=/sys/class/power_supply/macsmc-battery; AC=/sys/class/power_supply/macsmc-ac
H=$(grep -l '^macsmc_hwmon$' /sys/class/hwmon/hwmon*/name | head -1 | xargs dirname)
TCMB=$(grep -l '^TCMb$' $H/temp*_label | head -1 | sed 's/_label$/_input/')
BL=$(ls -d /sys/class/backlight/*/ | head -1)
KEYS=/sys/kernel/debug/macsmc-hwmon/keys
mkdir -p "$OUT"
[ "$(cat $AC/online)" = 1 ] || { echo "AC is not online"; exit 2; }
CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour); END0=$(cat $BAT/charge_control_end_threshold)
restore() { echo "${CB0:-auto}" > $BAT/charge_behaviour 2>/dev/null; echo "${END0:-80}" > $BAT/charge_control_end_threshold 2>/dev/null
            echo "restored charge_behaviour=$(cat $BAT/charge_behaviour) end=$(cat $BAT/charge_control_end_threshold)"; }
trap restore EXIT INT TERM
pkill -f 'glmark2.*--run-forever' && echo "killed a stray glmark2 --run-forever"
tc() { echo $(( $(cat $TCMB) / 1000 )); }
setarm() {
  case $1 in
    inhibit)   echo "${END0}" > $BAT/charge_control_end_threshold; echo inhibit-charge > $BAT/charge_behaviour ;;
    charge)    echo auto > $BAT/charge_behaviour; echo 100 > $BAT/charge_control_end_threshold ;;
    discharge) echo "${END0}" > $BAT/charge_control_end_threshold; echo force-discharge > $BAT/charge_behaviour ;;
  esac
}
cond() { echo "$(date +%T) arm=$1 status=$(cat $BAT/status) cap=$(cat $BAT/capacity) bat_power_uW=$(cat $BAT/power_now) bat_current_uA=$(cat $BAT/current_now)" \
  "ac_online=$(cat $AC/online) ac_limit_uW=$(cat $AC/input_power_limit 2>/dev/null) brightness=$(cat ${BL}brightness) TCMb=$(tc)C" \
  "profile=$(cat /sys/class/platform-profile/*/profile 2>/dev/null) pstr_uW=$(cat $H/power1_input)"; }
for r in $(seq 1 $ROUNDS); do
  for a in $ARMS; do
    [ "$(cat $BAT/capacity)" -lt 40 ] && { echo "battery below 40 %: stop"; exit 3; }
    setarm $a; sleep 20
    for i in $(seq 1 60); do [ "$(tc)" -le 55 ] && break; sleep 5; done
    [ "$(tc)" -ge 100 ] && { echo "TCMb $(tc) C: stop"; exit 4; }
    L=$a-r$r; cond $a | tee -a "$OUT/conditions.txt"
    cat $KEYS > "$OUT/$L-keys.txt" 2>/dev/null
    B=""; [ "$r" = 1 ] && B=--bench
    python3 -I $D/gpu-pm-measure.py $L "$OUT/$L" --idle 20 --loads paced-heavy:30,paced-finish:30,glmark-terrain:40 $B > "$OUT/$L.log" 2>&1
    cp /sys/kernel/debug/aurora-g17/power "$OUT/$L-power-end.txt" 2>/dev/null
    cat "/sys/kernel/debug/"*performance-controller*/status > "$OUT/$L-clpc-end.txt" 2>/dev/null
    cond $a-end | tee -a "$OUT/conditions.txt"
    grep -E 'score|lat_avg_us [0-9]+ lat_p50' "$OUT/$L/"*.load 2>/dev/null | sed "s|^|$L |" | tee -a "$OUT/scores.txt"
  done
done
echo done
