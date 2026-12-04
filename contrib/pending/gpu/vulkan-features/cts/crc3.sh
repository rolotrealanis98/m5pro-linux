#!/bin/bash
# crc3.sh: rt.scene soft vs hardware for parameter variants (lines: TAG PARAMS...); prints secondary_shadow both ways
O=/home/rolo/vkcts/results2/crc3; mkdir -p $O; chown rolo $O; h0=$(pgrep -x Hyprland)
HW="ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1"
run() { t=$1 envs=$2 tag=$3; shift 3; E=/opt/$t
  runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json $envs \
    timeout 300 /opt/gpubench/bin/gpubench-rt-vk --test rt.scene --depths 1 --runs 1 --run-ms 300 --warmup-ms 200 --png $O/$tag.png "$@" > $O/$tag.json 2>$O/$tag.err
  grep -o '"secondary_shadow":[0-9]*' $O/$tag.json | cut -d: -f2; }
while read -r tag params; do [ -n "$tag" ] || continue; P=(); for p in $params; do P+=(--param $p); done
  M="crc3 mark $tag $(date +%s%N)"; echo "$M" > /dev/kmsg
  s=$(run mesa-aurora-20261124-tip-soft-rt2 ASAHI_M5_SOFT_RT=1 $tag-soft "${P[@]}"); h=$(run ${T:-mesa-aurora-20261124-tip-hwrq3} "$HW" $tag-hw "${P[@]}")
  echo "$tag [$params] soft=$s hw=$h diff=$(( ${s:-0} - ${h:-0} ))"
  f=$(dmesg | sed -n "/$M/,\$p" | grep -iE "recovery|GPU work of a client|timed out|submit failed" | head -2); [ -n "$f" ] && echo "FAULT $f"
  [ "$(pgrep -x Hyprland)" = "$h0" ] || { echo HYPRLAND CHANGED; exit 9; }
done
