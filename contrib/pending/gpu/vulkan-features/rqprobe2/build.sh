#!/bin/bash
# build.sh: compile rqprobe2 and its SPIR-V in container gpu-vk-4 (run through kbuild-submit).
# Sources are copied to out/probe2-src, binaries land in out/probe2-build (both overwritten in place).
set -e
H=/Volumes/m5pro/bench/vulkan-features
mkdir -p $H/out/probe2-src/shaders $H/out/probe2-build/shaders
cp -f $H/probe2/rqprobe2.c $H/probe2/common.inc $H/out/probe2-src/
cp -f $H/probe2/shaders/*.comp $H/out/probe2-src/shaders/
container start gpu-vk-4 >/dev/null 2>&1 || true
container exec gpu-vk-4 bash -c '
set -e
cd /out/probe2-src
for s in shaders/*.comp; do glslangValidator --target-env vulkan1.3 -o /out/probe2-build/shaders/$(basename $s .comp).spv $s >/dev/null; done
cc -O2 -Wall -o /out/probe2-build/rqprobe2 rqprobe2.c -ldl -lm
ls -la /out/probe2-build /out/probe2-build/shaders'
