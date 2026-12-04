#!/bin/bash
# paced-heavy alone vs with a light 60 fps paced client beside it (same boot, same charge state), 2 rounds.
set -u
P=/home/rolo/gpu-ab/power2; O=/home/rolo/gpu-power-2b/warm; mkdir -p $O; chown rolo $O
BAT=/sys/class/power_supply/macsmc-battery; CB0=$(sed -n 's/.*\[\(.*\)\].*/\1/p' $BAT/charge_behaviour)
trap 'echo $CB0 > $BAT/charge_behaviour' EXIT
echo inhibit-charge > $BAT/charge_behaviour
pkill -f 'glmark2.*--run-forever'
echo "start status=$(cat $BAT/status) brightness=$(cat /sys/class/backlight/*/brightness | head -1) TCMb=$(cat $(grep -lx TCMb /sys/class/hwmon/hwmon3/temp*_label | sed s/label/input/))"
for r in 1 2; do
  bash $P/load.sh paced-heavy $O/alone-$r.load 30; sleep 5
  bash $P/load.sh paced-flush $O/bg-$r.load 40 & sleep 3
  bash $P/load.sh paced-heavy $O/withbg-$r.load 30; wait; sleep 5
  for f in alone withbg; do echo "$f-$r $(tail -1 $O/$f-$r.load)"; done
done
