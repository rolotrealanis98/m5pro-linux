#!/bin/bash
# finish-gaming.sh TREE: after finish-hwrq6.sh, the phase 2 checks of TREE on the daily kernel, under the Mac lock.
H=/Volumes/m5pro/bench; M=$H/session-20261123/mbp; T=$1; R=$H/vulkan-features/results/$T; mkdir -p $R
K=7.3.0-gccd8d4ac1ab1; ok() { [ "$($M 'uname -r' 2>/dev/null)" = $K ]; }
until grep -q "^finished" $H/vulkan-features/results/mesa-aurora-20261125-tip-hwrq6/finish.log 2>/dev/null; do sleep 60; done
until ok; do sleep 60; done
until ok; do sleep 60; done; lockf $H/.mac-lock $M "[ \$(uname -r) = $K ] || exit 7; NOGLMARK=1 bash /root/verify-tree.sh $T /home/rolo/vkcts/verify-$T; bash /root/crcsrc.sh '$T||
$T||trace=pipeline'" > $R/verify.txt 2>&1 </dev/null; echo "verify rc=$?"
while :; do GROUPS_FILE=groups-gaming.txt bash $H/vulkan-features/tools/cts-hwrq6.sh $T /home/rolo/vkcts/results-$T >> $R/cts-driver.log 2>&1; rc=$?
  [ $rc = 7 ] || break; echo "cts paused (kernel) $(date +%T)"; sleep 60; until ok; do sleep 60; done; done; echo "cts rc=$rc"
echo finished $(date +%T)
