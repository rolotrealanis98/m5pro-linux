#!/bin/bash
# x86 over the native context: vulkaninfo, vkcube, DXVK bench. $1 = tag
o=/var/tmp/venus-test/x86n-${1:-x}.txt
R=$HOME/.local/share/fex-emu/RootFS/Ubuntu_24_04; D=/opt/dxvk-test-20261125
export WINEPREFIX=$D/prefix WINEDEBUG=-all
{
echo "VK_ICD_FILENAMES=$VK_ICD_FILENAMES"
echo "== x86 vulkaninfo"; timeout 120 $R/usr/bin/vulkaninfo --summary 2>&1 | grep -E "deviceName|driverName|driverInfo|apiVersion|ERROR|rror" | head
echo "== x86 vkcube 600"; s=$(date +%s%N); timeout 120 $R/usr/bin/vkcube --c 600 >/var/tmp/venus-test/x86n-vkcube.txt 2>&1; rc=$?; e=$(date +%s%N); echo "rc=$rc ms=$(( (e - s) / 1000000 ))"; tail -2 /var/tmp/venus-test/x86n-vkcube.txt
echo "== x86 glxinfo (zink)"; timeout 60 $R/usr/bin/glxinfo -B 2>&1 | grep -E "renderer string|rror" | head -3
for it in 64 256; do
  echo "-- DXVK iter=$it"; (cd $D/app-dxvk; WINEDLLOVERRIDES="d3d11,dxgi=n,b" timeout 90 $D/wine/bin/wine d3d11bench.exe 12 1920 1080 $it 2>&1 | grep -E "adapter|RESULT|rror")
done
$D/wine/bin/wineserver -k
} > $o 2>&1
