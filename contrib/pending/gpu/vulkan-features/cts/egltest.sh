#!/bin/bash
# egltest.sh TREE: Qt 6 OpenGL window (qml6) and kitty with TREE, without GLIBC_TUNABLES, in the live session env
E=/opt/$1
printf 'import QtQuick\nWindow { visible: true; width: 200; height: 100; Timer { interval: 1500; running: true; onTriggered: Qt.quit() } }\n' > /tmp/egltest.qml; chmod 644 /tmp/egltest.qml
ov=(env -u GLIBC_TUNABLES LD_LIBRARY_PATH=$E/lib __EGL_VENDOR_LIBRARY_FILENAMES=$E/share/glvnd/egl_vendor.d/50_aurora.json LIBGL_DRIVERS_PATH=$E/lib/dri GBM_BACKENDS_PATH=$E/lib/gbm VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json VK_ICD_FILENAMES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json)
echo "== $1 qml6 (QSG_RHI_BACKEND=opengl)"; /root/sitting-tools/sess.sh "${ov[@]}" QSG_RHI_BACKEND=opengl QSG_INFO=1 timeout 20 qml6 /tmp/egltest.qml 2>&1 | grep -iE "egl|static tls|renderer|GL_|abort|rhi" | head -6; echo "rc=${PIPESTATUS[0]}"
if command -v kitty >/dev/null; then echo "== $1 kitty"; /root/sitting-tools/sess.sh "${ov[@]}" timeout 8 kitty --hold=no -e sleep 2 2>&1 | grep -iE "egl|tls|error" | head -4; echo "rc=${PIPESTATUS[0]}"; fi
