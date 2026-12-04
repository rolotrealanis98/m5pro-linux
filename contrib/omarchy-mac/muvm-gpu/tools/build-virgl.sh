#!/usr/bin/env bash
# build-virgl.sh: build a virglrenderer ref in an Arch Linux ARM container into /opt/virglrenderer-$TAG (staged, tarball in $OUT).
#   REF=aurora-native-context TAG=aurora-20261125 kbuild-slot tools/build-virgl.sh
set -euo pipefail
NAME=${NAME:-gaming-vm-build}
REPO=${REPO:-/Volumes/m5pro/bench/gaming-vm-gpu/src/virglrenderer}
REF=${REF:?}; TAG=${TAG:?}; OUT=${OUT:-/Volumes/m5pro/bench/gaming-vm-gpu/out}
JOBS=${KB_CPUS:-8}; PREFIX=/opt/virglrenderer-$TAG
FULL=$(git -C "$REPO" rev-parse "$REF^{commit}")
mkdir -p "$OUT/src" "$OUT/virgl-$TAG"
SRC_TAR=$OUT/src/virgl-$TAG-${FULL:0:12}.tar
[[ -f "$SRC_TAR" ]] || git -C "$REPO" archive --format=tar "$FULL" -o "$SRC_TAR"
source "$(dirname "$0")/container.sh"
container exec -e CCACHE_DIR=/ccache -e PREFIX="$PREFIX" -e TAG="$TAG" -e JOBS="$JOBS" -e FULL="$FULL" \
  -e SRC_TAR="/out/src/$(basename "$SRC_TAR")" "$NAME" bash -c '
set -euo pipefail
export PATH=/usr/lib/ccache/bin:$PATH
L=/out/virgl-$TAG; S=/root/virgl-src-$TAG; B=/root/virgl-build-$TAG
rm -rf $S $B; mkdir -p $S; tar -C $S -xf $SRC_TAR
meson setup $B $S --prefix $PREFIX --libdir lib --buildtype release -Dvenus=true -Ddrm-renderers=asahi,msm \
  -Dvideo=false -Dtests=false -Dplatforms=egl,glx >$L/meson.log 2>&1
ninja -C $B -j $JOBS >$L/ninja.log 2>&1
rm -rf $L/stage; DESTDIR=$L/stage meson install -C $B >$L/install.log 2>&1
echo $FULL > $L/stage$PREFIX/VIRGL_COMMIT
tar --owner=0 --group=0 -C $L/stage/opt -cf - virglrenderer-$TAG | zstd -T8 -q -f -o /out/virglrenderer-$TAG.tar.zst
echo built $FULL'
