#!/bin/bash
# Same pixel workload: GLES (native) and D3D11 (x86 Wine: DXVK / wined3d). $1 = tag, $2 = host|guest
o=/var/tmp/venus-test/cmp-${1:-x}.txt
D=/opt/dxvk-test-20261125; G=/var/tmp/venus-test/glbench; S=3408x2112; W=3408; H=2112
export WINEPREFIX=$D/prefix WINEDEBUG=-all
{
echo "== $(uname -r) $2"
for it in 64 256; do
  echo "-- glbench GLES iter=$it (MESA_LOADER_DRIVER_OVERRIDE=${MESA_LOADER_DRIVER_OVERRIDE:-default})"; timeout 60 $G 12 $W $H $it 2>&1 | grep -E "renderer|RESULT"
  if [ "$2" = guest ]; then
    echo "-- glbench GLES iter=$it asahi"; MESA_LOADER_DRIVER_OVERRIDE=asahi timeout 60 $G 12 $W $H $it 2>&1 | grep -E "renderer|RESULT"
    echo "-- DXVK iter=$it"; (cd $D/app-dxvk; WINEDLLOVERRIDES="d3d11,dxgi=n,b" timeout 90 $D/wine/bin/wine d3d11bench.exe 12 1920 1080 $it 2>&1 | grep -E "adapter|RESULT")
    echo "-- wined3d iter=$it"; (cd $D/app; timeout 90 $D/wine/bin/wine d3d11bench.exe 12 1920 1080 $it 2>&1 | grep -E "adapter|RESULT")
  fi
done
[ "$2" = guest ] && $D/wine/bin/wineserver -k
} > $o 2>&1
