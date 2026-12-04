#!/bin/bash
# GPU smoke + bench; runs in the muvm guest or on the host. $1 = tag. Output /var/tmp/venus-test/bench-$1.txt
unset VK_LOADER_DEBUG
o=/var/tmp/venus-test/bench-${1:-x}.txt
S="-b vertex:duration=5 -b texture:duration=5 -b shading:shading=phong:duration=5 -b cube:duration=5 -b effect2d:duration=5"
G="-b build:use-vbo=true:duration=5 -b texture:duration=5 -b shading:shading=phong:duration=5 -b refract:duration=5 -b terrain:duration=5"
{
echo "== $(date -Is) $(uname -r) pagesize=$(getconf PAGESIZE) DISPLAY=$DISPLAY"
echo "== vulkaninfo"; vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName|driverInfo|apiVersion" 
echo "== vkmark headless"; timeout 120 vkmark --winsys headless $S 2>&1 | grep -v "^\s*$" | tail -12
echo "== glxinfo"; timeout 20 glxinfo -B 2>&1 | grep -E "renderer|version string|Accelerated|direct" 
echo "== glmark2 offscreen"; timeout 120 glmark2 --off-screen $G 2>&1 | grep -E "\]|Score|Error|rror" | tail -12
echo "== vkcube 600 frames (xcb)"; s=$(date +%s%N); timeout 60 vkcube --c 600 >/dev/null 2>&1; rc=$?; e=$(date +%s%N); echo "rc=$rc ms=$(( (e - s) / 1000000 )) fps=$(( 600000000000 / (e - s + 1) ))"
echo "== end"
} > $o 2>&1
