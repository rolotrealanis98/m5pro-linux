#!/bin/bash
# verify-tree.sh TREE OUTDIR : the session checks of mesa-verify.sh for an /opt tree that is NOT the session's: every
# Mesa variable is overridden for each command only (sess.sh runs as rolo in the live Hyprland env), GLIBC_TUNABLES
# unset. vulkaninfo, vkcube 10 s, vkfeat-probe rq/rtp, eglinfo, glmark2-es2-wayland (full; NOGLMARK=1 skips it). Root on the Mac.
T=$1; O=$2; E=/opt/$T; S=/root/sitting-tools/sess.sh; mkdir -p $O; chown rolo $O
ov=(env -u GLIBC_TUNABLES LD_LIBRARY_PATH=$E/lib __EGL_VENDOR_LIBRARY_FILENAMES=$E/share/glvnd/egl_vendor.d/50_aurora.json
    LIBGL_DRIVERS_PATH=$E/lib/dri GBM_BACKENDS_PATH=$E/lib/gbm VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json
    VK_ICD_FILENAMES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json ASAHI_M5_BRINGUP=1 ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1
    ASAHI_M5_RQ_CANDIDATE_API=1 ASAHI_M5_NATIVE_RT=1)
M="verify-tree mark $T $(date +%s%N)"; echo "$M" > /dev/kmsg; h0=$(pgrep -x Hyprland)
echo "== $T $(cat $E/MESA_COMMIT) kernel $(uname -r) $(date -Is)"
echo "== vulkaninfo --summary"; $S "${ov[@]}" vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName|driverInfo|apiVersion"
echo "== vkcube 10 s"; $S "${ov[@]}" timeout 10 vkcube --wsi wayland > $O/vkcube.out 2>&1; echo "vkcube rc=$? (124 = ran the full 10 s)"; tail -2 $O/vkcube.out
echo "== vkfeat-probe rq"; $S "${ov[@]}" bash -c 'cd /home/rolo/vkfeat && ./vkfeat-probe -s spv rq' 2>&1 | tail -3
echo "== vkfeat-probe rtp"; $S "${ov[@]}" bash -c 'cd /home/rolo/vkfeat && ./vkfeat-probe -s spv rtp' 2>&1 | tail -3
echo "== eglinfo (wayland)"; $S "${ov[@]}" eglinfo -B 2>&1 | sed -n "/Wayland platform/,/X11 platform/p" | grep -iE "renderer|version string" | head -3
if [ -z "${NOGLMARK:-}" ]; then echo "== glmark2-es2-wayland (full)"; $S "${ov[@]}" timeout 900 glmark2-es2-wayland > $O/glmark2.txt 2>&1; echo "rc=$?"; grep -E "GL_RENDERER|Score" $O/glmark2.txt; fi
echo "== GPU fault lines since mark"; dmesg | sed -n "/$M/,\$p" | grep -iE "aurora|g17|asahi" | grep -iE "fault|recover|timed out|crash|lost|hang" | tail -5; echo "(end)"
[ "$(pgrep -x Hyprland)" = "$h0" ] && echo "Hyprland unchanged ($h0)" || echo "HYPRLAND CHANGED"
