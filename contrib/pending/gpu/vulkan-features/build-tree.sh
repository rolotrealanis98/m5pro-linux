#!/usr/bin/env bash
# Build one aurora-silicon/mesa source tree (a git ref of a local clone, e.g. a branch with PRs merged in)
# for aarch64 in an Arch Linux ARM container and stage it under PREFIX, side by side with the system Mesa.
# Same two-stage recipe and options as contrib/distro/pkg/mesa-aurora/build-container.sh (tools build with LLVM,
# native tree links neither LLVM nor SPIRV-Tools), but the source comes from `git archive` of the local clone, so
# refs that are not on aurora-wip (PR branches, local merges) build too.
#
#   REPO=/Volumes/m5pro/bench/vulkan-features/mesa-full REF=vk-soft TAG=20261124-soft \
#   OUT=/Volumes/m5pro/bench/vulkan-features/out build-tree.sh
# Output: $OUT/<TAG>/stage/opt/mesa-aurora-<TAG>, $OUT/mesa-aurora-<TAG>.tar.zst (+ .sha256), logs in $OUT/<TAG>/
set -euo pipefail
NAME=${NAME:-gpu-vk-1}
REPO=${REPO:?}; REF=${REF:?}; TAG=${TAG:?}; OUT=${OUT:?}
JOBS=${JOBS:-8}
PREFIX=/opt/mesa-aurora-$TAG
mkdir -p "$OUT/src" "$OUT/$TAG"
FULL=$(git -C "$REPO" rev-parse "$REF^{commit}")
[[ -f "$OUT/src/$TAG.tar" ]] || git -C "$REPO" archive --format=tar "$FULL" -o "$OUT/src/$TAG.tar"
container list 2>/dev/null | grep -q "^$NAME " || {
  container run -d --name "$NAME" -m 16g -c "$JOBS" -v "$OUT:/out" menci/archlinuxarm:base-devel sleep infinity >/dev/null
  container exec "$NAME" bash -c '
    sed -i "/^\[options\]/a DisableSandbox" /etc/pacman.conf
    pacman-key --init; pacman-key --populate archlinuxarm; pacman -Syu --noconfirm --needed
    pacman -S --noconfirm --needed git meson ninja python-mako python-yaml python-packaging python-ply rust rust-bindgen \
      clang llvm libclc spirv-llvm-translator spirv-tools cbindgen glslang libdrm expat libglvnd libx11 libxcb libxext \
      libxfixes libxrandr libxshmfence libxxf86vm wayland wayland-protocols vulkan-headers vulkan-icd-loader \
      libdisplay-info lm_sensors zlib zstd xcb-util-keysyms bison flex ccache >/dev/null'; }
container exec -e FULL="$FULL" -e TAG="$TAG" -e PREFIX="$PREFIX" -e JOBS="$JOBS" "$NAME" bash -c '
set -euo pipefail
L=/out/$TAG; S=/root/src-$TAG; T=/root/tools-$TAG; B=/root/build-$TAG
rm -rf $S; mkdir -p $S; tar -C $S -xf /out/src/$TAG.tar
export MESA_GIT_SHA1_OVERRIDE=$FULL
common=(--buildtype plain --wrap-mode nodownload -Db_pie=true -Db_ndebug=true -Dplatforms=x11,wayland
  -Dgallium-drivers=asahi,zink,softpipe -Degl=enabled -Dgbm=enabled -Dglx=dri -Dgles1=enabled -Dgles2=enabled
  -Dglvnd=enabled -Dglvnd-vendor-name=aurora -Dvideo-codecs= -Dvulkan-layers= -Dexpat=enabled -Dzstd=enabled
  -Dlmsensors=enabled -Dlibunwind=disabled -Dvalgrind=disabled)
[[ -f $T/build.ninja ]] || meson setup $T $S --prefix /usr "${common[@]}" -Dvulkan-drivers=asahi -Dllvm=enabled \
  -Dgallium-rusticl=false -Dbuild-tests=false >$L/meson-tools.log 2>&1
ninja -C $T -j $JOBS src/compiler/clc/mesa_clc src/compiler/spirv/vtn_bindgen2 src/asahi/clc/asahi_clc >$L/ninja-tools.log 2>&1
printf "%s\n" "[binaries]" "mesa_clc = '"'"'$T/src/compiler/clc/mesa_clc'"'"'" \
  "vtn_bindgen2 = '"'"'$T/src/compiler/spirv/vtn_bindgen2'"'"'" "asahi_clc = '"'"'$T/src/asahi/clc/asahi_clc'"'"'" > /root/tools-$TAG.ini
rm -rf $B
export CFLAGS="-O2 -pipe -fno-plt" CXXFLAGS="-O2 -pipe -fno-plt" RUSTFLAGS="-C opt-level=2"   # makepkg -O2; plain buildtype is -O0 otherwise
meson setup $B $S --prefix "$PREFIX" --libdir lib "${common[@]}" --native-file /root/tools-$TAG.ini -Dvulkan-drivers=asahi \
  -Dllvm=disabled -Dspirv-tools=disabled -Dmesa-clc=system -Dprecomp-compiler=system -Dgallium-rusticl=false \
  -Dbuild-tests=true >$L/meson-build.log 2>&1
ninja -C $B -j $JOBS >$L/ninja-build.log 2>&1
rm -rf $L/stage; DESTDIR=$L/stage meson install -C $B --no-rebuild >$L/install.log 2>&1
P=$L/stage$PREFIX
install -d $P/share/glvnd/egl_vendor.d
printf "{\n    \"file_format_version\" : \"1.0.0\",\n    \"ICD\" : {\n        \"library_path\" : \"%s/lib/libEGL_aurora.so.0\"\n    }\n}\n" "$PREFIX" > $P/share/glvnd/egl_vendor.d/50_aurora.json
echo $FULL > $P/MESA_COMMIT
find $P/lib -name "*.so*" -type f -exec strip --strip-unneeded {} +
tar --owner=0 --group=0 -C $L/stage/opt -cf - "$(basename "$PREFIX")" | zstd -T8 -q -f -o /out/mesa-aurora-$TAG.tar.zst
(cd /out && sha256sum mesa-aurora-$TAG.tar.zst > mesa-aurora-$TAG.tar.zst.sha256)
echo built $FULL' && echo "BUILT $TAG $FULL"
