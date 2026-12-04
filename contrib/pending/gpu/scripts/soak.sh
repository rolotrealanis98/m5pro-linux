#!/bin/bash
# Sustained GPU soak with a 1 Hz thermal/power log (gpu-power-2b, lever 2). Root, ON the MacBook, AC plugged.
#   soak.sh OUTDIR LABEL [MINUTES=10] [CPU_THREADS=0]
# Load: glmark2 terrain (800x600, workspace 5, silent) as MINUTES consecutive 60 s scenes in one process, so the
# score is printed per minute; CPU_THREADS > 0 adds that many sha256sum /dev/zero busy loops (combined SoC load).
# Log: TCMb, Tg08 (GPU die), hottest Tp/Tm key, fans (input/target), PSTR, firmware GPU W, budget, limiter,
# cpufreq of each cluster, battery status. Safety: every load stops if TCMb stays >= 100 C for 5 s.
# Writes nothing to the machine except charge_behaviour inhibit-charge (restored on exit) so charging does not
# mix into PSTR or the heat.
set -u
OUT=${1:?outdir}; L=${2:?label}; MIN=${3:-10}; CPU=${4:-0}
mkdir -p "$OUT"; LOG=$OUT/$L.tsv; GL=$OUT/$L.glmark
BAT=/sys/class/power_supply/macsmc-battery; BL=$(ls -d /sys/class/backlight/*/ | head -1)
H=$(grep -l '^macsmc_hwmon$' /sys/class/hwmon/hwmon*/name | head -1 | xargs dirname)
key() { grep -lx "$1" $H/temp*_label 2>/dev/null | head -1 | sed 's/_label$/_input/'; }
TCMB=$(key TCMb); TG=$(key Tg08); TPS=$(for k in Tp00 Tp0C Tm00 Tm1E; do key $k; done)
CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour)
PIDS=()
stop() { for p in "${PIDS[@]}"; do kill "$p" 2>/dev/null; done; pkill -f '^glmark2-es2-wayland --size 800x600 -b terrain' 2>/dev/null
         pkill -f '^sha256sum /dev/zero' 2>/dev/null; echo "${CB0:-auto}" > $BAT/charge_behaviour 2>/dev/null; }
trap stop EXIT INT TERM
pkill -f 'glmark2.*--run-forever' && echo "killed a stray glmark2 --run-forever"
echo inhibit-charge > $BAT/charge_behaviour
mc() { cat "$1" 2>/dev/null || echo 0; }
echo "$(date +%T) $L start: status=$(cat $BAT/status) cap=$(cat $BAT/capacity) brightness=$(cat ${BL}brightness) TCMb=$(( $(mc $TCMB) / 1000 ))C" \
     "fans=$(cat $H/fan1_input)/$(cat $H/fan2_input) profile=$(cat /sys/class/platform-profile/*/profile 2>/dev/null) kernel=$(uname -r)" | tee "$OUT/$L.start"
# glmark2 through Hyprland (same as gpu-ab/power2/load.sh), MIN scenes of 60 s
U=rolo; XRD=/run/user/$(id -u $U); HIS=$(ls -t $XRD/hypr | head -1)
MESA_ENV="$(grep -v '^#' /etc/mesa-aurora/session.env | xargs)"
B=""; for i in $(seq 1 $MIN); do B="$B -b terrain:duration=60"; done
printf '#!/bin/bash\nenv %s glmark2-es2-wayland --size 800x600%s > %s 2>&1\necho EXIT $? >> %s\n' "$MESA_ENV" "$B" "$GL" "$GL" > $OUT/cur-soak.sh
chown $U $OUT/cur-soak.sh "$OUT"; : > "$GL"; chown $U "$GL"
runuser -u $U -- env XDG_RUNTIME_DIR=$XRD HYPRLAND_INSTANCE_SIGNATURE=$HIS hyprctl dispatch "hl.dsp.exec_cmd(\"bash $OUT/cur-soak.sh\", {workspace = \"5 silent\"})" >/dev/null
for i in $(seq 1 $CPU); do nice -n 5 sha256sum /dev/zero & PIDS+=($!); done
echo -e "t\tTCMb\tTg08\tTcpu\tfan1\tfan2\tfan1_tg\tfan2_tg\tpstr_mw\tgpu_mw\tbudget_mw\tlimiter\tlimit\tf0\tf6\tf12\tbat" > "$LOG"
hot=0; T=$(( MIN * 60 + 15 )); t0=$SECONDS
while [ $((SECONDS - t0)) -le $T ]; do
  t=$((SECONDS - t0))
  p=$(grep gpu_power_mw /sys/kernel/debug/aurora-g17/power)
  g() { echo "$p" | tr ' ' '\n' | sed -n "s/^$1=//p"; }
  tc=$(mc $TCMB); tcpu=0; for f in $TPS; do v=$(mc $f); [ "$v" -gt "$tcpu" ] && tcpu=$v; done
  echo -e "$t\t$tc\t$(mc $TG)\t$tcpu\t$(cat $H/fan1_input)\t$(cat $H/fan2_input)\t$(cat $H/fan1_target)\t$(cat $H/fan2_target)\t$(( $(cat $H/power1_input) / 1000 ))\t$(g gpu_power_mw)\t$(g power_budget_mw)\t$(g limiter_mask)\t$(g limiter_limit)\t$(cat /sys/devices/system/cpu/cpufreq/policy0/scaling_cur_freq)\t$(cat /sys/devices/system/cpu/cpufreq/policy6/scaling_cur_freq)\t$(cat /sys/devices/system/cpu/cpufreq/policy12/scaling_cur_freq)\t$(cat $BAT/status)" >> "$LOG"
  if [ "$tc" -ge 100000 ]; then hot=$((hot+1)); else hot=0; fi
  [ $hot -ge 5 ] && { echo "ABORT at $t s: TCMb $tc" | tee -a "$OUT/$L.start"; break; }
  grep -q '^EXIT' "$GL" && [ $t -gt 30 ] && break
  sleep 1
done
stop
grep -E 'terrain|EXIT' "$GL" | tee "$OUT/$L.scores"
awk -F'\t' 'NR>1{n++; if($2>m)m=$2; s+=$9; if($5>f)f=$5} END{printf "samples %d TCMb_max %.1f C pstr_avg %.1f W fan1_max %d\n", n, m/1000, s/n/1000, f}' "$LOG" | tee -a "$OUT/$L.start"
