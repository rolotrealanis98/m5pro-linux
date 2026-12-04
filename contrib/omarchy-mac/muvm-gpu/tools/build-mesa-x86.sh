#!/usr/bin/env bash
# build-mesa-x86.sh: Borealis (asahi Vulkan) for x86_64, built natively in an amd64 Ubuntu 24.04 container (Rosetta),
# so it loads against the FEX Ubuntu 24.04 RootFS. Prefix /opt/mesa-aurora-x86_64-$TAG. Vulkan only (GL in the guest is zink).
#   REPO=/Volumes/m5pro/bench/vulkan-features/mesa-hwrq4 REF=vk-hwrq4 TAG=20261125-tip-hwrq4b kbuild-slot tools/build-mesa-x86.sh
set -euo pipefail
NAME=${NAME:-gaming-vm-x86}
REPO=${REPO:?}; REF=${REF:?}; TAG=${TAG:?}; OUT=${OUT:-/Volumes/m5pro/bench/gaming-vm-gpu/out}
JOBS=${KB_CPUS:-8}; PREFIX=/opt/mesa-aurora-x86_64-$TAG
FULL=$(git -C "$REPO" rev-parse "$REF^{commit}")
mkdir -p "$OUT/src" "$OUT/x86-$TAG"
SRC_TAR=$OUT/src/mesa-$TAG-${FULL:0:12}.tar
[[ -f "$SRC_TAR" ]] || git -C "$REPO" archive --format=tar "$FULL" -o "$SRC_TAR"
if container list -a 2>/dev/null | grep -q "^$NAME "; then container start "$NAME" >/dev/null 2>&1 || true
else
  container run -d --platform linux/amd64 --name "$NAME" -m "${KB_MEM:-24g}" -c "$JOBS" -v "$OUT:/out" docker.io/library/ubuntu:24.04 sleep infinity >/dev/null
  container exec "$NAME" bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    build-essential pkg-config ninja-build python3-pip python3-mako python3-yaml python3-packaging python3-ply glslang-tools \
    libdrm-dev libexpat1-dev zlib1g-dev libzstd-dev libx11-dev libx11-xcb-dev libxcb1-dev libxcb-dri3-dev libxcb-present-dev \
    libxcb-sync-dev libxcb-randr0-dev libxcb-shm0-dev libxcb-xfixes0-dev libxcb-keysyms1-dev libxext-dev libxfixes-dev libxrandr-dev \
    libxshmfence-dev libxxf86vm-dev libwayland-dev wayland-protocols libwayland-bin libudev-dev libdisplay-info-dev \
    llvm-18-dev libclang-18-dev clang-18 libclc-18-dev libllvmspirvlib-18-dev spirv-tools bison flex zstd ca-certificates git >/dev/null
    pip3 install --break-system-packages -q "meson>=1.6" >/dev/null'
fi
container exec -e FULL="$FULL" -e TAG="$TAG" -e PREFIX="$PREFIX" -e JOBS="$JOBS" -e SRC_TAR="/out/src/$(basename "$SRC_TAR")" "$NAME" bash -c '
set -euo pipefail
export PATH=/usr/local/bin:/usr/lib/llvm-18/bin:$PATH
L=/out/x86-$TAG; S=/root/src-$TAG; B=/root/build-$TAG; T=/root/tools-$TAG
rm -rf $S; mkdir -p $S; tar -C $S -xf $SRC_TAR
export MESA_GIT_SHA1_OVERRIDE=$FULL
common=(--buildtype plain --wrap-mode nodownload -Db_ndebug=true -Dplatforms=x11,wayland -Dgallium-drivers= -Dopengl=false
  -Degl=disabled -Dgbm=disabled -Dglx=disabled -Dgles1=disabled -Dgles2=disabled -Dvideo-codecs= -Dvulkan-layers=
  -Dexpat=enabled -Dzstd=enabled -Dlibunwind=disabled -Dvalgrind=disabled -Dlmsensors=disabled)
[[ -f $T/build.ninja ]] || meson setup $T $S --prefix /usr "${common[@]}" -Dvulkan-drivers=asahi -Dllvm=enabled \
  -Dgallium-rusticl=false -Dbuild-tests=false >$L/meson-tools.log 2>&1
ninja -C $T -j $JOBS src/compiler/clc/mesa_clc src/compiler/spirv/vtn_bindgen2 src/asahi/clc/asahi_clc >$L/ninja-tools.log 2>&1
printf "%s\n" "[binaries]" "mesa_clc = '"'"'$T/src/compiler/clc/mesa_clc'"'"'" \
  "vtn_bindgen2 = '"'"'$T/src/compiler/spirv/vtn_bindgen2'"'"'" "asahi_clc = '"'"'$T/src/asahi/clc/asahi_clc'"'"'" > $T.ini
rm -rf $B
export CFLAGS="-O2 -pipe" CXXFLAGS="-O2 -pipe"
meson setup $B $S --prefix "$PREFIX" --libdir lib "${common[@]}" --native-file $T.ini -Dvulkan-drivers=asahi -Dllvm=disabled \
  -Dspirv-tools=disabled -Dmesa-clc=system -Dprecomp-compiler=system -Dgallium-rusticl=false -Dbuild-tests=false >$L/meson-build.log 2>&1
ninja -C $B -j $JOBS >$L/ninja-build.log 2>&1
rm -rf $L/stage; DESTDIR=$L/stage meson install -C $B --no-rebuild >$L/install.log 2>&1
P=$L/stage$PREFIX; echo $FULL > $P/MESA_COMMIT
find $P/lib -name "*.so*" -type f -exec strip --strip-unneeded {} +
tar --owner=0 --group=0 -C $L/stage/opt -cf - "$(basename "$PREFIX")" | zstd -T8 -q -f -o /out/mesa-aurora-x86_64-$TAG.tar.zst
ls -la $P/lib $P/share/vulkan/icd.d; echo built $FULL'
