#!/bin/bash
# Round trip through both Apple JPEG engines (V4L2 m2m nodes, driver apple-jpeg): encode a test frame, decode the JPEG in
# userspace, compare luma. Root or video group. Bounded; touches nothing but files in OUT.
#   bash run.sh [OUT-DIR]       needs gcc (or a prebuilt ajpeg-roundtrip next to this file), v4l2-ctl, djpeg (libjpeg-turbo)
D=$(cd "$(dirname "$0")" && pwd); OUT=${1:-/home/rolo/jpeg-rt}; mkdir -p "$OUT"; cd "$OUT" || exit 1
[ -x "$D/ajpeg-roundtrip" ] && T="$D/ajpeg-roundtrip" || { cc -O2 -Wall -o "$OUT/ajpeg-roundtrip" "$D/ajpeg-roundtrip.c" -lm && T="$OUT/ajpeg-roundtrip"; } || exit 1
rc=0
for dev in $(for d in /dev/video*; do v4l2-ctl -d "$d" --info 2>/dev/null | grep -q "Driver name *: apple-jpeg" && echo "$d"; done); do
  n=${dev##*/}
  for spec in "1920 1080 75" "1920 1080 95" "640 480 75" "4096 2304 90"; do
    set -- $spec; tag=$n-$1x$2-q$3
    echo "== $dev $1x$2 q$3"
    timeout 30 "$T" -d "$dev" -w "$1" -h "$2" -q "$3" -n 5 -o "$tag.jpg" -s "$tag-src.pgm" || { echo "RESULT $tag FAIL (tool)"; rc=1; continue; }
    djpeg -grayscale -pnm "$tag.jpg" > "$tag-dec.pgm" 2>"$tag.djpeg.err" || { echo "RESULT $tag FAIL (djpeg: $(head -1 "$tag.djpeg.err"))"; rc=1; continue; }
    "$T" --psnr "$tag-src.pgm" "$tag-dec.pgm" | sed "s/^/RESULT $tag /" | tee "$tag.psnr"; grep -q PASS "$tag.psnr" || rc=1
  done
done
dmesg | grep -iE "apple-jpeg|jpeg" | grep -iE "timeout|reset|fail|error|broken" | tail -5
echo "rc=$rc"; exit $rc
