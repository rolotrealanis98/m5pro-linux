#!/bin/bash
# DXVK check in the guest: x86 Wine (FEX) + DXVK 3.1.1 + d3d11bench. $1 = tag
o=/var/tmp/venus-test/dxvk-${1:-x}.txt
D=/opt/dxvk-test-20261125
export WINEPREFIX=$D/prefix WINEDEBUG=-all DXVK_LOG_LEVEL=info DXVK_LOG_PATH=/var/tmp/venus-test
{
echo "== wineboot"; s=$(date +%s); timeout 400 $D/wine/bin/wine wineboot -i >/var/tmp/venus-test/wineboot.txt 2>&1; echo "rc=$? secs=$(( $(date +%s) - s ))"; tail -3 /var/tmp/venus-test/wineboot.txt
echo "== DXVK d3d11bench 1920x1080 iter=64 15s"
cd $D/app-dxvk; WINEDLLOVERRIDES="d3d11,dxgi=n,b" timeout 120 $D/wine/bin/wine d3d11bench.exe 15 1920 1080 64 2>&1 | grep -v "^\s*$" | tail -12
echo "== DXVK log"; grep -E "info:  (DXVK|Vulkan|Device|  )|Found device|Using|err:|warn:" /var/tmp/venus-test/d3d11bench_d3d11.log 2>/dev/null | head -25
echo "== wined3d d3d11bench 1920x1080 iter=64 15s"
cd $D/app; timeout 120 $D/wine/bin/wine d3d11bench.exe 15 1920 1080 64 2>&1 | grep -v "^\s*$" | tail -6
echo "== wineserver -k"; $D/wine/bin/wineserver -k
} > $o 2>&1
