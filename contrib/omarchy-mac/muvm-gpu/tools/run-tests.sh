#!/bin/bash
# On the Mac as root: run guest-diag.sh inside muvm in the given mode. $1 = venus|drm, $2 = tag
mode=$1; tag=$2; shift 2
V=/opt/virglrenderer-aurora-20261125b; B=/opt/mesa-aurora-20261124-tip-hwrq4b; VG=/opt/venus-guest-20261125
pass="-e VK_LOADER_DEBUG=error,warn,driver -e ASAHI_M5_BRINGUP -e ASAHI_M5_NATIVE_AS -e ASAHI_M5_RQ_INSTANCES -e ASAHI_M5_RQ_CANDIDATE_API"
MUVM=${MUVM:-muvm}
if [ $mode = venus ]; then
  extra="--gpu-mode venus -e VK_ICD_FILENAMES=$VG/virtio_icd.aarch64.json -e VK_DRIVER_FILES=$VG/virtio_icd.aarch64.json"
elif [ $mode = drmvenus ]; then
  MUVM=/opt/muvm-gpu-20261125/bin/muvm
  extra="--gpu-mode drm+venus -e VK_ICD_FILENAMES=$B/share/vulkan/icd.d/asahi_icd.aarch64.json:$VG/virtio_icd.aarch64.json -e VK_DRIVER_FILES=$B/share/vulkan/icd.d/asahi_icd.aarch64.json:$VG/virtio_icd.aarch64.json -e __EGL_VENDOR_LIBRARY_FILENAMES -e __GLX_VENDOR_LIBRARY_NAME -e GBM_BACKENDS_PATH"
else
  extra="--gpu-mode drm -e VK_ICD_FILENAMES -e VK_DRIVER_FILES -e __EGL_VENDOR_LIBRARY_FILENAMES -e __GLX_VENDOR_LIBRARY_NAME -e GBM_BACKENDS_PATH"
fi
cd /tmp
install -d -o rolo -g rolo -m 700 /run/user/1001/m5gpu-test; /root/sitting-tools/sess.sh env ${HOSTENV:-} XDG_RUNTIME_DIR=/run/user/1001/m5gpu-test DISPLAY=:0 LD_LIBRARY_PATH=$V/lib:$B/lib timeout 400 $MUVM -i --mem=8192 $extra $pass "$@" -- ${GUEST_SCRIPT:-/var/tmp/venus-test/guest-diag.sh} $tag > /var/tmp/venus-test/host-$tag.txt 2>&1
echo "muvm rc=$?"; tail -30 /var/tmp/venus-test/host-$tag.txt; echo "=== guest"; cat /var/tmp/venus-test/diag-$tag.txt /var/tmp/venus-test/bench-$tag.txt 2>/dev/null
