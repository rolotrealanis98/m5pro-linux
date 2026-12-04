#!/bin/bash
# shim-gdb.sh OUTFILE CASE GDBCMDS... : one dEQP-VK case on the noop drm-shim (g17s) under gdb (build-dev-dbg),
# each extra argument one gdb command run after the breakpoints are set (e.g. "break file.c:123"). Batch mode.
O=$1; C=$2; shift 2
container start gpu-vk-4 >/dev/null 2>&1 || true
args=(); for a in "$@"; do args+=(-ex "$a"); done
printf '%q ' "${args[@]}" > "$O.cmds"
container exec -e CASE="$C" -e CO="/out/${O#/Volumes/m5pro/bench/vulkan-features/out/}" -e BDIR="${BDIR:-/root/build-dev-dbg}" \
  -e HW="${HW-ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1}" gpu-vk-4 bash -c '
cd /root/vkcts/vulkan-cts
ICD=$(ls $BDIR/src/asahi/vulkan/*icd*.json | head -1)
eval "set -- $(cat $CO.cmds)"
timeout 300 env LD_PRELOAD=$BDIR/src/asahi/drm-shim/libasahi_noop_drm_shim.so ASAHI_SHIM_CHIP=g17s VK_DRIVER_FILES=$ICD \
  MESA_SHADER_CACHE_DISABLE=true $HW gdb -batch -ex "set breakpoint pending on" "$@" -ex run -ex bt -ex continue -ex bt \
  --args ./deqp-vk --deqp-case=$CASE --deqp-surface-type=fbo --deqp-visibility=hidden --deqp-log-filename=/tmp/g.qpa > $CO 2>&1
tail -5 $CO'
