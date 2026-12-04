#!/bin/bash
# finish-hwrq6.sh: wait for the daily kernel, then the rest of the tip-hwrq6 verification, each step under the Mac lock.
H=/Volumes/m5pro/bench; M=$H/session-20261123/mbp; R=$H/vulkan-features/results/mesa-aurora-20261125-tip-hwrq6; T=mesa-aurora-20261125-tip-hwrq6
K=7.3.0-gccd8d4ac1ab1; ok() { [ "$($M 'uname -r' 2>/dev/null)" = $K ]; }
until ok; do sleep 60; done; echo "daily kernel back $(date +%T)"
# A test-kernel boot of another agent stops a group with rc 7: wait for the daily and go on (finished groups are skipped).
while :; do bash $H/vulkan-features/tools/cts-hwrq6.sh $T /home/rolo/vkcts/results-hwrq6 >> $R/cts-driver.log 2>&1; rc=$?
  [ $rc = 7 ] || break; echo "cts paused (kernel) $(date +%T)"; sleep 60; until ok; do sleep 60; done; done
echo "cts done $(date +%T)"
until ok; do sleep 60; done; lockf $H/.mac-lock $M "[ \$(uname -r) = $K ] || exit 7; bash /root/verify-tree.sh $T /home/rolo/vkcts/verify-hwrq6" > $R/verify.txt 2>&1 </dev/null; echo "verify rc=$?"
until ok; do sleep 60; done; lockf $H/.mac-lock $M "[ \$(uname -r) = $K ] || exit 7; bash /root/egltest.sh mesa-aurora-20261124-tip-hwrq4b; bash /root/egltest.sh $T" > $R/egltest.txt 2>&1 </dev/null; echo "egl rc=$?"
L="$T||aabbcorner 1 24
$T||aabbcorner 4 32
$T||aabbcts 16 32
$T||aabb 8 24
$T||grid 16 8
$T||grid 64 16
$T||grid 16 32 1
$T||grid 16 8 1 1
$T||instm 32
$T||inst 64"
until ok; do sleep 60; done; lockf $H/.mac-lock $M "[ \$(uname -r) = $K ] || exit 7; bash /root/mac-probe.sh /home/rolo/vkcts/probe-hwrq6 '$L'" > $R/probes.txt 2>&1 </dev/null; echo "probes rc=$?"
echo finished $(date +%T)
