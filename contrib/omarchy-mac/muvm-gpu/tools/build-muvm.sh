#!/usr/bin/env bash
# build-muvm.sh: build a muvm ref (release) in the Arch Linux ARM container into /opt/muvm-$TAG (tarball in $OUT).
set -euo pipefail
NAME=${NAME:-gaming-vm-build}
REPO=${REPO:-/Volumes/m5pro/bench/gaming-vm-gpu/src/muvm}
REF=${REF:?}; TAG=${TAG:?}; OUT=${OUT:-/Volumes/m5pro/bench/gaming-vm-gpu/out}
JOBS=${KB_CPUS:-8}; PREFIX=/opt/muvm-$TAG
FULL=$(git -C "$REPO" rev-parse "$REF^{commit}")
mkdir -p "$OUT/src" "$OUT/muvm-$TAG"
SRC_TAR=$OUT/src/muvm-$TAG-${FULL:0:12}.tar
[[ -f "$SRC_TAR" ]] || git -C "$REPO" archive --format=tar "$FULL" -o "$SRC_TAR"
source "$(dirname "$0")/container.sh"
container exec -e PREFIX="$PREFIX" -e TAG="$TAG" -e JOBS="$JOBS" -e FULL="$FULL" \
  -e SRC_TAR="/out/src/$(basename "$SRC_TAR")" "$NAME" bash -c '
set -euo pipefail
pacman -S --noconfirm --needed libkrun clang >/dev/null 2>&1
L=/out/muvm-$TAG; S=/root/muvm-src-$TAG
rm -rf $S; mkdir -p $S; tar -C $S -xf $SRC_TAR; cd $S
export CARGO_HOME=/root/.cargo-muvm
cargo build --release --locked -j $JOBS >$L/cargo.log 2>&1
rm -rf $L/stage; install -d $L/stage$PREFIX/bin
for b in target/release/muvm*; do [[ -f $b && -x $b ]] && install -m755 $b $L/stage$PREFIX/bin/; done
echo $FULL > $L/stage$PREFIX/MUVM_COMMIT
tar --owner=0 --group=0 -C $L/stage/opt -cf - muvm-$TAG | zstd -T8 -q -f -o /out/muvm-$TAG.tar.zst
ls $L/stage$PREFIX/bin; echo built $FULL'
