#!/bin/bash
# crcsrc.sh "TREE|ENV|PARAMS" lines: gpubench rt.scene (medium, 1 run) with hardware RT; prints secondary_shadow
O=/home/rolo/vkcts/results4/crcsrc; mkdir -p $O; chown rolo $O; h0=$(pgrep -x Hyprland); n=0
HW="ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1"
while IFS='|' read -r t envs params; do [ -n "$t" ] || continue; n=$((n+1)); E=/opt/$t; P=(); for p in $params; do P+=(--param $p); done
  M="crcsrc mark $n $(date +%s%N)"; echo "$M" > /dev/kmsg
  [ "$envs" = soft ] && env2="ASAHI_M5_SOFT_RT=1" || env2="$HW $envs"
  runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json $env2 \
    timeout 300 /opt/gpubench/bin/gpubench-rt-vk --test rt.scene --depths 1 --runs 1 --run-ms 300 --warmup-ms 200 --png $O/$n.png "${P[@]}" > $O/$n.json 2>$O/$n.err
  echo "$n [$t] [$envs] [$params] secondary_shadow=$(grep -o '"secondary_shadow":[0-9]*' $O/$n.json | cut -d: -f2) crc=$(grep -o '"image_crc32":"[0-9a-f]*"' $O/$n.json | cut -d'"' -f4)"
  f=$(dmesg | sed -n "/$M/,\$p" | grep -iE "recovery|GPU work of a client|timed out|submit failed" | head -2); [ -n "$f" ] && { echo "FAULT $f"; exit 8; }
  [ "$(pgrep -x Hyprland)" = "$h0" ] || { echo HYPRLAND CHANGED; exit 9; }
done <<< "$1"
