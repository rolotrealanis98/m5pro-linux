#!/usr/bin/env bash
# Build deqp-vk (Khronos Vulkan CTS) for aarch64 in the gpu-vk-1 Arch Linux ARM container.
#   OUT=/Volumes/m5pro/bench/vulkan-features/out CTS_TAG=vulkan-cts-1.4.7.1 build-cts.sh
# Output: $OUT/vulkan-cts-<tag>-aarch64.tar.zst (deqp-vk + its data dirs; run from inside the extracted dir).
set -euo pipefail
NAME=${NAME:-gpu-vk-1}; OUT=${OUT:?}; CTS_TAG=${CTS_TAG:-vulkan-cts-1.4.7.1}; JOBS=${JOBS:-8}
container exec -e CTS_TAG="$CTS_TAG" -e JOBS="$JOBS" "$NAME" bash -c '
set -euo pipefail
pacman -S --noconfirm --needed cmake libpng python wayland libxcb libx11 >/dev/null
S=/root/cts; [[ -d $S/.git ]] || git clone -q --depth 1 -b "$CTS_TAG" https://github.com/KhronosGroup/VK-GL-CTS.git $S
cd $S && python3 external/fetch_sources.py >/out/cts-fetch.log 2>&1
cmake -S . -B /root/cts-build -G Ninja -DCMAKE_BUILD_TYPE=Release -DDEQP_TARGET=default -DSELECTED_BUILD_TARGETS=deqp-vk >/out/cts-cmake.log 2>&1
ninja -C /root/cts-build -j $JOBS deqp-vk >/out/cts-ninja.log 2>&1
D=/root/cts-build/external/vulkancts/modules/vulkan; mkdir -p /root/ctspkg/vulkan-cts
cp -r $D/deqp-vk $D/vulkan /root/ctspkg/vulkan-cts/; cp -r /root/cts-build/external/vulkancts/data/* /root/ctspkg/vulkan-cts/ 2>/dev/null || true
tar --owner=0 --group=0 -C /root/ctspkg -cf - vulkan-cts | zstd -T8 -q -f -o /out/vulkan-cts-$CTS_TAG-aarch64.tar.zst
(cd /out && sha256sum vulkan-cts-$CTS_TAG-aarch64.tar.zst > vulkan-cts-$CTS_TAG-aarch64.tar.zst.sha256); echo cts built'
