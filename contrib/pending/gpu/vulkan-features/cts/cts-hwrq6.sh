#!/bin/bash
# cts-hwrq6.sh TREE RUNDIR: the hwrq6 CTS groups (groups-hw6.txt; GROUPS_FILE overrides), one vkcts3.sh call per group, each under the shared Mac lock; stops if the Mac is not on the daily kernel.
H=/Volumes/m5pro/bench; T=$1; R=$2
ENVS="ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1"
while read -r line; do [ -n "$line" ] || continue; g=${line%% *}
  lockf $H/.mac-lock $H/session-20261123/mbp "[ \"\$(uname -r)\" = ${KERNEL:-7.3.0-gccd8d4ac1ab1} ] || { echo wrong kernel \$(uname -r); exit 7; }; echo '$line' > /root/g-$g.txt; SLICE=1000 STALL=120 bash /root/vkcts3.sh $T '$ENVS' $R /root/g-$g.txt; tail -3 $R/log" < /dev/null
  rc=$?; echo "group $g rc=$rc $(date +%T)"; [ $rc = 7 ] && exit 7
done < $H/vulkan-features/tools/${GROUPS_FILE:-groups-hw6.txt}
