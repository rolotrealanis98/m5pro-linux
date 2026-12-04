#!/bin/bash
# shim-probe.sh ARGS... : run out/probe2-build/rqprobe2 ARGS on the noop drm-shim (g17s) against build-dev.
container start gpu-vk-4 >/dev/null 2>&1 || true
container exec -e ARGS="$*" gpu-vk-4 bash -c '
B=/root/build-dev; ICD=$(ls $B/src/asahi/vulkan/*icd*.json | head -1)
cd /out/probe2-build && timeout 120 env LD_PRELOAD=$B/src/asahi/drm-shim/libasahi_noop_drm_shim.so ASAHI_SHIM_CHIP=g17s \
  VK_DRIVER_FILES=$ICD ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1 \
  ./rqprobe2 -s shaders $ARGS 2>&1 | head -20; echo "rc=${PIPESTATUS[0]}"'
