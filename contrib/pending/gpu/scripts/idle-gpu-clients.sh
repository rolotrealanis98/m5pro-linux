#!/bin/bash
# Who uses the GPU at idle, per charging state (gpu-power-2b, lever 1). Root, ON the MacBook, AC plugged, hands off.
#   idle-gpu-clients.sh [SECONDS=20] [ARMS="inhibit charge inhibit charge"]
# Per arm: set the charge state, settle 20 s, then over SECONDS: GPU engine time per process (fdinfo drm-engine-*),
# GPU powered share (debugfs power, 4 Hz), PSTR and heatpipe medians, CPU time per process (top 6).
# Writes only charge_behaviour / charge_control_end_threshold, restored on exit.
set -u
S=${1:-20}; ARMS=${2:-inhibit charge inhibit charge}
BAT=/sys/class/power_supply/macsmc-battery; END0=$(cat $BAT/charge_control_end_threshold)
CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour)
H=$(grep -l '^macsmc_hwmon$' /sys/class/hwmon/hwmon*/name | head -1 | xargs dirname)
trap 'echo $CB0 > $BAT/charge_behaviour; echo $END0 > $BAT/charge_control_end_threshold' EXIT
trap 'exit 1' INT TERM HUP PIPE
eng() { grep -H -E '^drm-(client-id|engine-[a-z]+):' /proc/[0-9]*/fdinfo/* 2>/dev/null |
        awk -F'[/:\t ]+' '{pid=$3; fd=$5; if($6=="drm-client-id") id[pid" "fd]=$7; else e[pid" "fd]+=$7}
             END{for(k in e){split(k,a," "); c=id[k]; if(!(c in seen)){seen[c]=1; t[a[1]]+=e[k]}} for(p in t) print p, t[p]}'; }
cpu() { for p in /proc/[0-9]*; do echo "${p#/proc/} $(awk '{print $14+$15}' $p/stat 2>/dev/null)"; done; }
for a in $ARMS; do
  case $a in inhibit) echo $END0 > $BAT/charge_control_end_threshold; echo inhibit-charge > $BAT/charge_behaviour ;;
             charge) echo auto > $BAT/charge_behaviour; echo 100 > $BAT/charge_control_end_threshold ;;
             discharge) echo $END0 > $BAT/charge_control_end_threshold; echo force-discharge > $BAT/charge_behaviour ;; esac
  sleep 20
  e0=$(eng); c0=$(cpu); on=0; n=0; ps=(); hs=()
  end=$((SECONDS + S))
  while [ $SECONDS -lt $end ]; do
    grep -q 'cores_powered=true' /sys/kernel/debug/aurora-g17/power && on=$((on+1)); n=$((n+1))
    ps+=($(cat $H/power1_input)); hs+=($(cat $H/power4_input)); sleep 0.25
  done
  e1=$(eng); c1=$(cpu)
  med() { printf '%s\n' "$@" | sort -n | awk '{a[NR]=$1} END{printf "%.2f", a[int((NR+1)/2)]/1e6}'; }
  echo "== $a status=$(cat $BAT/status) bat_W=$(( $(cat $BAT/power_now) / 1000000 )) powered=$on/$n PSTR_med=$(med "${ps[@]}") heat_med=$(med "${hs[@]}")"
  join <(echo "$e0" | sort) <(echo "$e1" | sort) | awk -v s=$S '{d=$3-$2; if(d>0) printf "%s %.1f ms/s\n", $1, d/1e6/s}' | sort -k2 -rn | head -6 |
    while read p v u; do echo "  gpu $p $(cat /proc/$p/comm 2>/dev/null) $v $u"; done
  join <(echo "$c0" | sort) <(echo "$c1" | sort) | awk '{d=$3-$2; if(d>0) print $1, d}' | sort -k2 -rn | head -6 |
    while read p v; do echo "  cpu $p $(cat /proc/$p/comm 2>/dev/null) ${v} ticks"; done
done
