#!/bin/bash
# shim-list.sh OUTDIR LISTFILE : run a dEQP-VK case list on the asahi noop drm-shim (g17s, DEV build /root/build-dev in
# gpu-vk-4) in slices of 200 per process, to find compiler crashes and hangs without a GPU (results are meaningless:
# submissions are no-ops). A crashing/hanging case is recorded in OUTDIR/crashes.tsv and the slice resumes after it.
set -u
O=$1; L=$2; NAME=${NAME:-gpu-vk-4}
case $O in /Volumes/m5pro/bench/vulkan-features/out/*) CO=/out/${O#/Volumes/m5pro/bench/vulkan-features/out/};; *) echo "OUTDIR under out/"; exit 2;; esac
mkdir -p "$O"; cp "$L" "$O/list.txt"
container exec -e CO="$CO" -e TMO="${TMO:-900}" -e STALL="${STALL:-120}" -e BDIR="${BDIR:-/root/build-dev}" \
  -e HW="${HW-ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1}" "$NAME" bash -c '
set -u; C=/root/vkcts/vulkan-cts; B=$BDIR
ICD=$(ls $B/src/asahi/vulkan/*icd*.json | head -1); SHIM=$B/src/asahi/drm-shim/libasahi_noop_drm_shim.so
cd $CO; split -l 200 -d -a 3 list.txt s.
for s in s.???; do l=$s; n=$s
  while [ -s $l ]; do
    (cd $C; env LD_PRELOAD=$SHIM ASAHI_SHIM_CHIP=g17s VK_DRIVER_FILES=$ICD VK_ICD_FILENAMES=$ICD MESA_SHADER_CACHE_DISABLE=true $HW \
      timeout $TMO ./deqp-vk --deqp-caselist-file=$CO/$l --deqp-log-images=disable --deqp-log-shader-sources=disable --deqp-surface-type=fbo \
      --deqp-visibility=hidden --deqp-log-filename=$CO/$n.qpa > $CO/$n.out 2>&1) & p=$!; last=-1; still=0; stalled=0
    while kill -0 $p 2>/dev/null; do sleep 2; sz=$(stat -c %s $CO/$n.out); if [ "$sz" = "$last" ]; then still=$((still+2)); else still=0; last=$sz; fi
      if [ $still -ge $STALL ]; then stalled=1; pkill -KILL -f "deqp-log-filename=$CO/$n.qpa"; break; fi; done
    wait $p; rc=$?; [ $stalled = 1 ] && rc=124
    if grep -q "^DONE!" $n.out && [ $rc -ne 124 ]; then break; fi
    c=$(grep -oE "^Test case .[^ ]+." $n.out | tail -1 | sed "s/^Test case .//; s/...$//")
    [ -n "$c" ] || { echo "$n no case started rc=$rc" >> crashes.tsv; break; }
    printf "%s\t%s\n" "$c" "rc=$rc" >> crashes.tsv
    awk -v c="$c" "f{print} \$0==c{f=1}" $l > $n.r; l=$n.r; n=$n.r
  done
done
echo "unhandled: $(cat *.out | grep -c Unhandled)"; cat crashes.tsv 2>/dev/null | wc -l'
