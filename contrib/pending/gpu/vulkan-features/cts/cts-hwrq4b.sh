#!/bin/bash
# cts-hwrq4.sh TREE RUNDIR: the Results 3 CTS groups, one vkcts2.sh call per group, each under the shared Mac lock.
H=/Volumes/m5pro/bench; T=$1; R=$2
ENVS="ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1"
while read -r line; do [ -n "$line" ] || continue; g=${line%% *}
  lockf $H/.mac-lock $H/session-20261123/mbp "echo '$line' > /root/g-$g.txt; SLICE=1000 STALL=120 bash /root/vkcts2.sh $T '$ENVS' $R /root/g-$g.txt; tail -3 $R/log" < /dev/null
  echo "group $g rc=$? $(date +%T)"
done < $H/vulkan-features/tools/groups-hw4.txt
