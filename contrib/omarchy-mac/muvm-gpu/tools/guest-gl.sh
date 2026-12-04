#!/bin/bash
# GL diag + heavier bench in the guest (or host). $1 = tag
unset VK_LOADER_DEBUG
o=/var/tmp/venus-test/gl-${1:-x}.txt
{
echo "== $(uname -r) DISPLAY=$DISPLAY"; env | grep -E "MESA|LIBGL|EGL|GLX|GBM|VK_ICD" 
echo "== glxinfo"; timeout 20 glxinfo -B 2>&1 | head -20
echo "== eglinfo"; EGL_LOG_LEVEL=debug timeout 20 eglinfo -B -p surfaceless 2>&1 | head -30
echo "== vkmark 4K headless"; timeout 100 vkmark --winsys headless -s 3840x2160 -b shading:shading=phong:duration=8 -b texture:duration=8 -b effect2d:duration=8 2>&1 | grep -E "FPS|Score|rror"
echo "== glmark2 4K offscreen"; timeout 100 glmark2 --off-screen -s 3840x2160 -b terrain:duration=8 -b refract:duration=8 -b shading:shading=phong:duration=8 2>&1 | grep -E "FPS|Score|rror"
echo "== vulkaninfo devices"; vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName"
} > $o 2>&1
