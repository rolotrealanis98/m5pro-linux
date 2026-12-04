#!/bin/bash
# x86 (FEX) GPU check inside the guest. $1 = tag
o=/var/tmp/venus-test/x86-${1:-x}.txt
R=$HOME/.local/share/fex-emu/RootFS/Ubuntu_24_04
{
echo "== native"; vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName"
echo "== x86 vulkaninfo"; timeout 120 $R/usr/bin/vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName|driverInfo|apiVersion|ERROR|rror" | head
echo "== x86 vkcube 600 frames"; s=$(date +%s%N); timeout 120 $R/usr/bin/vkcube --c 600 >/var/tmp/venus-test/x86-vkcube.txt 2>&1; rc=$?; e=$(date +%s%N); echo "rc=$rc ms=$(( (e - s) / 1000000 ))"; tail -3 /var/tmp/venus-test/x86-vkcube.txt
echo "== x86 glxinfo (default env)"; timeout 60 $R/usr/bin/glxinfo -B 2>&1 | grep -E "renderer string|core profile version|Accelerated|rror" | head
echo "== x86 glxinfo (zink)"; MESA_LOADER_DRIVER_OVERRIDE=zink timeout 60 $R/usr/bin/glxinfo -B 2>&1 | grep -E "renderer string|core profile version|Accelerated|rror" | head
} > $o 2>&1
