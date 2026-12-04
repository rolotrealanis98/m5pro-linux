#!/bin/bash
# mac-probe.sh OUTDIR "LINES" : run rqprobe2 cases on the MacBook (as root; the probe runs as rolo), one process
# per line, 60 s timeout each, dmesg + Hyprland check after each; stops at the first GPU recovery/fault line.
# LINES: newline-separated "TREE|ENV|ARGS" (TREE = /opt name, ENV = extra variables, ARGS = rqprobe2 arguments).
O=$1; mkdir -p $O; chown rolo $O
P=/home/rolo/rqprobe2; H0=$(pgrep -x Hyprland)
HW="ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1"
n=0
while IFS='|' read -r tree envs args; do
  [ -n "$tree" ] || continue; n=$((n+1)); E=/opt/$tree
  M="rqprobe2 mark $n $(date +%s%N)"; echo "$M" > /dev/kmsg
  runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib \
    VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json VK_ICD_FILENAMES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json \
    $HW $envs timeout 60 $P/rqprobe2 -s $P/shaders $args > $O/$n.txt 2>&1
  rc=$?
  echo "$n rc=$rc [$tree] [$envs] [$args] $(grep -E '^(PASS|FAIL|SKIP)' $O/$n.txt | tail -1)" | tee -a $O/summary
  f=$(dmesg | sed -n "/$M/,\$p" | grep -iE "aurora|g17|asahi" | grep -iE "fault|recover|timed out|submit failed|client" | head -3)
  [ -n "$f" ] && { echo "GPU LINE after $n: $f" | tee -a $O/summary; break; }
  [ "$(pgrep -x Hyprland)" = "$H0" ] || { echo "HYPRLAND CHANGED after $n" | tee -a $O/summary; break; }
done <<< "$2"
