#!/bin/bash
# glbuf.sh ROUNDS : glmark2 'buffer' scene (native GL, 800x600, 5 s) per tree, with and without GALLIUM_THREAD=0
O=/home/rolo/vkcts/results2/glbuf; mkdir -p $O; chown rolo $O; h0=$(pgrep -x Hyprland)
for r in $(seq 1 ${1:-3}); do for t in mesa-aurora-20261117 mesa-aurora-20261124-tip-hwrq3; do for th in default GALLIUM_THREAD=0; do
  E=/opt/$t; M="glbuf mark $t $th r$r"; echo "$M" > /dev/kmsg
  runuser -u rolo -- env XDG_RUNTIME_DIR=/run/user/1001 WAYLAND_DISPLAY=wayland-1 HOME=/home/rolo LD_LIBRARY_PATH=$E/lib \
    __EGL_VENDOR_LIBRARY_FILENAMES=$E/share/glvnd/egl_vendor.d/50_aurora.json LIBGL_DRIVERS_PATH=$E/lib/dri GBM_BACKENDS_PATH=$E/lib/gbm \
    $( [ $th = default ] || echo $th ) timeout 60 glmark2-es2-wayland --size 800x600 -b buffer:duration=5 > $O/$t-$th-r$r.txt 2>&1
  echo "r$r $t $th $(grep -oE 'FPS: [0-9]+' $O/$t-$th-r$r.txt | head -1) $(grep -m1 -oE 'GL_RENDERER: .*' $O/$t-$th-r$r.txt | cut -c1-50)"
  f=$(dmesg | sed -n "/$M/,\$p" | grep -iE "aurora|g17|asahi" | grep -iE "fault|timed out|recover|submit failed" | head -2); [ -n "$f" ] && echo "FAULT $f"
  [ "$(pgrep -x Hyprland)" = "$h0" ] || { echo HYPRLAND CHANGED; exit 9; }
done; done; done
