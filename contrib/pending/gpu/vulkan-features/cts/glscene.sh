#!/bin/bash
# glscene.sh ROUNDS TREE... : glmark2-es2-wayland 11-scene set (800x600, 5 s each, as step 5) per tree and round, native
# GL, plus the buffer scene alone with and without GALLIUM_THREAD=0. Run as root on the MacBook; glmark2 runs as rolo in
# the running session (its Wayland socket), the session itself is not touched. Prints one line per run.
O=/home/rolo/vkcts/results4/glscene; mkdir -p $O; chown rolo $O; h0=$(pgrep -x Hyprland)
R=${1:-3}; shift
SC="-b build:duration=5 -b texture:duration=5 -b shading:duration=5 -b bump:duration=5 -b desktop:duration=5 -b buffer:duration=5 -b ideas:duration=5 -b terrain:duration=5 -b jellyfish:duration=5 -b effect2d:duration=5 -b pulsar:duration=5"
gl() { local t=$1 tag=$2; shift 2; E=/opt/$t
  runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 WAYLAND_DISPLAY=wayland-1 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib \
    __EGL_VENDOR_LIBRARY_FILENAMES=$E/share/glvnd/egl_vendor.d/50_aurora.json LIBGL_DRIVERS_PATH=$E/lib/dri GBM_BACKENDS_PATH=$E/lib/gbm \
    "$@" > $O/$t-$tag.txt 2>&1; }
check() { f=$(dmesg | sed -n "/$1/,\$p" | grep -iE "aurora|g17|asahi" | grep -iE "fault|timed out|recover|submit failed" | head -2)
  [ -n "$f" ] && { echo "FAULT $f"; exit 8; }; [ "$(pgrep -x Hyprland)" = "$h0" ] || { echo HYPRLAND CHANGED; exit 9; }; }
for r in $(seq 1 $R); do for t in "$@"; do
  M="glscene mark $t r$r $(date +%s%N)"; echo "$M" > /dev/kmsg
  gl $t scenes-r$r timeout 150 glmark2-es2-wayland --size 800x600 $SC
  echo "$t r$r: $(awk '/\[/{split($1,a,"[][]"); s=a[2]} /FPS:/{for(i=1;i<=NF;i++) if($i=="FPS:") printf "%s=%s ", s, $(i+1)}' $O/$t-scenes-r$r.txt) $(grep -o 'Score: [0-9]*' $O/$t-scenes-r$r.txt)"
  check "$M"
  for th in default GALLIUM_THREAD=0; do
    gl $t buffer-$th-r$r $( [ $th = default ] || echo env $th ) timeout 60 glmark2-es2-wayland --size 800x600 -b buffer:duration=5
    echo "$t r$r buffer-alone $th: $(grep -oE 'FPS: [0-9]+' $O/$t-buffer-$th-r$r.txt | head -1)"
  done
  check "$M"
done; done
