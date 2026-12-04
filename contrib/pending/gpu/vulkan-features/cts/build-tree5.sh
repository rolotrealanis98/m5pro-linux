#!/usr/bin/env bash
# build-tree5.sh (build-tree3.sh with commit-named source archives, container left running): build-tree2.sh plus `meson test --suite asahi`, and a DEV mode for incremental rebuilds.
#   REPO=/Volumes/m5pro/bench/vulkan-features/mesa-full REF=vk-hwrq4 TAG=20261124-tip-hwrq4 \
#   OUT=/Volumes/m5pro/bench/vulkan-features/out build-tree3.sh
# DEV=1: keep one source/build dir (/root/src-dev, /root/build-dev) in the container, sync the ref into it with
#        rsync --checksum (unchanged files keep their mtime), rebuild incrementally, run the asahi suite; no
#        install, no tarball. Logs in $OUT/dev-<TAG>/.
#        DEV also builds the asahi noop drm-shim (-Dtools=drm-shim), which the shim-based tests need.
# DBG=1 (DEV only): separate build dir /root/build-dev-dbg with -g, for debugging. DBG=2: /root/build-dev-dbg2,
#        -g and assertions on (NIR validation after every pass).
# TESTS="suite or test names" (DEV only): run those instead of the whole asahi suite.
# Container: gpu-vk-4 (own), --cap-add ALL as kbuild-image/AGENT-RULES.md requires.
set -euo pipefail
NAME=${NAME:-gpu-vk-4}
REPO=${REPO:?}; REF=${REF:?}; TAG=${TAG:?}; OUT=${OUT:?}
DEV=${DEV:-0}; TESTS=${TESTS:-}
JOBS=${KB_CPUS:-8}
PREFIX=/opt/mesa-aurora-$TAG
mkdir -p "$OUT/src" "$OUT/$TAG"
FULL=$(git -C "$REPO" rev-parse "$REF^{commit}")
SRC_TAR=$OUT/src/$TAG-${FULL:0:12}.tar   # commit in the name: a reused TAG never builds a stale archive
if [[ $DEV = 1 ]]; then SRC_TAR=$OUT/src/dev-$TAG-${FULL:0:12}.tar; mkdir -p "$OUT/dev-$TAG"; fi
[[ -f "$SRC_TAR" ]] || git -C "$REPO" archive --format=tar "$FULL" -o "$SRC_TAR"
if container list -a 2>/dev/null | grep -q "^$NAME "; then
  container start "$NAME" >/dev/null 2>&1 || true
else
  container run -d --cap-add ALL --name "$NAME" -m "${KB_MEM:-24g}" -c "$JOBS" -v "$OUT:/out" -v /Volumes/m5pro/bench/.ccache:/ccache menci/archlinuxarm:base-devel sleep infinity >/dev/null
  container exec "$NAME" bash -c '
    sed -i "/^\[options\]/a DisableSandbox" /etc/pacman.conf
    pacman-key --init; pacman-key --populate archlinuxarm; pacman -Syu --noconfirm --needed
    pacman -S --noconfirm --needed git meson ninja python-mako python-yaml python-packaging python-ply rust rust-bindgen \
      clang llvm libclc spirv-llvm-translator spirv-tools cbindgen glslang libdrm expat libglvnd libx11 libxcb libxext \
      libxfixes libxrandr libxshmfence libxxf86vm wayland wayland-protocols vulkan-headers vulkan-icd-loader \
      libdisplay-info lm_sensors zlib zstd xcb-util-keysyms bison flex ccache rsync gdb >/dev/null'
fi
set +e
container exec -e CCACHE_DIR=/ccache -e CCACHE_COMPILERCHECK=content -e FULL="$FULL" -e TAG="$TAG" -e PREFIX="$PREFIX" \
  -e JOBS="$JOBS" -e DEV="$DEV" -e DBG="${DBG:-}" -e TESTS="$TESTS" -e SRC_TAR="/out/src/$(basename "$SRC_TAR")" "$NAME" bash -c '
set -euo pipefail
export PATH=/usr/lib/ccache/bin:$PATH
if [[ $DEV = 1 ]]; then L=/out/dev-$TAG; S=/root/src-dev; B=/root/build-dev${DBG:+-dbg}${DBG/1/}; T=/root/tools-dev; X=/root/x-dev
else L=/out/$TAG; S=/root/src-$TAG; B=/root/build-$TAG; T=/root/tools-$TAG; X=; fi
if [[ -n $X ]]; then rm -rf $X; mkdir -p $X $S; tar -C $X -xf $SRC_TAR; rsync -a --checksum --delete $X/ $S/; rm -rf $X
else rm -rf $S; mkdir -p $S; tar -C $S -xf $SRC_TAR; fi
export MESA_GIT_SHA1_OVERRIDE=$FULL
common=(--buildtype plain --wrap-mode nodownload -Db_pie=true -Db_ndebug=true -Dplatforms=x11,wayland
  -Dgallium-drivers=asahi,zink,softpipe -Degl=enabled -Dgbm=enabled -Dglx=dri -Dgles1=enabled -Dgles2=enabled
  -Dglvnd=enabled -Dglvnd-vendor-name=aurora -Dvideo-codecs= -Dvulkan-layers= -Dexpat=enabled -Dzstd=enabled
  -Dlmsensors=enabled -Dlibunwind=disabled -Dvalgrind=disabled)
[[ -f $T/build.ninja ]] || meson setup $T $S --prefix /usr "${common[@]}" -Dvulkan-drivers=asahi -Dllvm=enabled \
  -Dgallium-rusticl=false -Dbuild-tests=false >$L/meson-tools.log 2>&1
ninja -C $T -j $JOBS src/compiler/clc/mesa_clc src/compiler/spirv/vtn_bindgen2 src/asahi/clc/asahi_clc >$L/ninja-tools.log 2>&1
printf "%s\n" "[binaries]" "mesa_clc = '"'"'$T/src/compiler/clc/mesa_clc'"'"'" \
  "vtn_bindgen2 = '"'"'$T/src/compiler/spirv/vtn_bindgen2'"'"'" "asahi_clc = '"'"'$T/src/asahi/clc/asahi_clc'"'"'" > $T.ini
[[ $DEV = 1 ]] || rm -rf $B
export CFLAGS="-O2 -pipe -fno-plt${DBG:+ -g}" CXXFLAGS="-O2 -pipe -fno-plt${DBG:+ -g}" RUSTFLAGS="-C opt-level=2"
[[ -f $B/build.ninja ]] || meson setup $B $S --prefix "$PREFIX" --libdir lib "${common[@]}" --native-file $T.ini \
  -Dvulkan-drivers=asahi -Dllvm=disabled -Dspirv-tools=disabled -Dmesa-clc=system -Dprecomp-compiler=system \
  -Dgallium-rusticl=false -Dbuild-tests=true >$L/meson-build.log 2>&1
[[ $DEV = 1 ]] && meson configure $B -Dtools=drm-shim >>$L/meson-build.log 2>&1
[[ ${DBG:-} = 2 ]] && meson configure $B -Db_ndebug=false >>$L/meson-build.log 2>&1
ninja -C $B -j $JOBS >$L/ninja-build.log 2>&1
set +e
if [[ $DEV = 1 && -n $TESTS ]]; then meson test -C $B --print-errorlogs $TESTS >$L/meson-test.log 2>&1
else meson test -C $B $( [[ $DEV = 1 ]] || echo --no-rebuild ) --print-errorlogs --suite asahi >$L/meson-test-asahi.log 2>&1; fi
trc=$?; set -e
echo "meson test rc=$trc"
[[ $DEV = 1 ]] && exit $trc
rm -rf $L/stage; DESTDIR=$L/stage meson install -C $B --no-rebuild >$L/install.log 2>&1
P=$L/stage$PREFIX
install -d $P/share/glvnd/egl_vendor.d
printf "{\n    \"file_format_version\" : \"1.0.0\",\n    \"ICD\" : {\n        \"library_path\" : \"%s/lib/libEGL_aurora.so.0\"\n    }\n}\n" "$PREFIX" > $P/share/glvnd/egl_vendor.d/50_aurora.json
echo $FULL > $P/MESA_COMMIT
find $P/lib -name "*.so*" -type f -exec strip --strip-unneeded {} +
tar --owner=0 --group=0 -C $L/stage/opt -cf - "$(basename "$PREFIX")" | zstd -T8 -q -f -o /out/mesa-aurora-$TAG.tar.zst
(cd /out && sha256sum mesa-aurora-$TAG.tar.zst > mesa-aurora-$TAG.tar.zst.sha256)
echo built $FULL tests rc=$trc
exit $trc'
rc=$?
# no container stop here: another job may be using the container (stop it by hand when all jobs are done)
[[ $rc = 0 ]] && echo "BUILT $TAG $FULL"
exit $rc
