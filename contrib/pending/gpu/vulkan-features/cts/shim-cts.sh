#!/bin/bash
# shim-cts.sh OUTDIR CASE... : run dEQP-VK cases one process each on the asahi noop drm-shim (ASAHI_SHIM_CHIP,
# default g17s) in container gpu-vk-4, against the DEV build (/root/build-dev of build-tree3.sh DEV=1). No GPU:
# shader compilation and command recording run, submissions are no-ops. A case still running after TMO seconds
# (default 60) gets two gdb backtraces 5 s apart (all threads) before it is killed. EXTRA_ENV adds variables.
# Results: OUTDIR/<n>.out, .bt (hangs), summary. Run through kbuild-submit.
set -u
O=$1; shift
mkdir -p "$O"
NAME=${NAME:-gpu-vk-4}
container start "$NAME" >/dev/null 2>&1 || true
HOSTO=$(cd "$O" && pwd)
case $HOSTO in /Volumes/m5pro/bench/vulkan-features/out/*) CO=/out/${HOSTO#/Volumes/m5pro/bench/vulkan-features/out/};;
  *) echo "OUTDIR must be under vulkan-features/out"; exit 2;; esac
printf '%s\n' "$@" > "$O/cases.txt"
container exec -e CO="$CO" -e TMO="${TMO:-60}" -e CHIP="${ASAHI_SHIM_CHIP:-g17s}" -e EXTRA_ENV="${EXTRA_ENV:-}" -e BDIR="${BDIR:-/root/build-dev}" \
  -e HW="${HW-ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1}" "$NAME" bash -c '
set -u
C=/root/vkcts/vulkan-cts
if [ ! -x $C/deqp-vk ]; then mkdir -p /root/vkcts; tar --zstd -C /root/vkcts -xf /out/vulkan-cts-1.4.7.1-aarch64.tar.zst; fi
B=${BDIR:-/root/build-dev}
ICD=$(ls $B/src/asahi/vulkan/*icd*.json | head -1)
SHIM=$B/src/asahi/drm-shim/libasahi_noop_drm_shim.so
echo "icd=$ICD shim=$SHIM chip=$CHIP hw=[$HW] extra=[$EXTRA_ENV]" > $CO/summary
n=0
while read -r c; do [ -n "$c" ] || continue; n=$((n+1))
  cd $C
  env LD_PRELOAD=$SHIM ASAHI_SHIM_CHIP=$CHIP VK_DRIVER_FILES=$ICD VK_ICD_FILENAMES=$ICD MESA_SHADER_CACHE_DISABLE=true $HW $EXTRA_ENV \
    ./deqp-vk --deqp-case="$c" --deqp-log-images=disable --deqp-log-shader-sources=disable --deqp-surface-type=fbo \
    --deqp-visibility=hidden --deqp-log-filename=$CO/$n.qpa > $CO/$n.out 2>&1 &
  p=$! t=0
  while kill -0 $p 2>/dev/null && [ $t -lt $TMO ]; do sleep 1; t=$((t+1)); done
  if kill -0 $p 2>/dev/null; then
    for k in 1 2; do gdb -p $p -batch -ex "thread apply all bt 40" >> $CO/$n.bt 2>&1; echo ===== >> $CO/$n.bt; sleep 5; done
    kill -9 $p; wait $p 2>/dev/null; r=HANG
  else wait $p; r="rc=$? $(grep -oE "^  (Pass|Fail|NotSupported|QualityWarning|CompatibilityWarning|InternalError|Crash)[^\n]*" $CO/$n.out | head -1)"; fi
  echo "$n $c $r" >> $CO/summary
done < $CO/cases.txt
cat $CO/summary'
