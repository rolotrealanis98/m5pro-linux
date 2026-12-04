#!/bin/zsh
# Build the v4 initramfs WITH the key store copies and pack a self-reverting test boot file (encryption-2 / -3). Studio only.
#   pack-enc.sh LABEL "<extra cmdline words>" [noselftest]      e.g. pack-enc.sh enc2 " m5.crypt_selftest=var/lib/m5-enc2/scratch.img m5.crypt_selftest_prompt=1"
# Needs /Volumes/m5pro/bench/encryption/keystore/{aurora-sep-keybag.bin,aurora-sep-refkey.bin[,aurora-sep-refkey-v2.bin]}
# (copied by the orchestrator from the Mac's /var/lib; mode 600; never committed). Writes under bench/ only.
# KBUILD (default kbuild-ane2293, the daily kernel 7.3.0-g0c6bb36ed14a), NEXT_M1N1 (default: the daily's silent aura loader),
# QUIET=1 (default) adds the daily's runtime/quiet cmdline words. NEXT_M1N1 (the daily's current loader) is passed through if set in the environment, exactly as for other requests.
set -eu
LABEL=${1:?label}; EXTRA=${2:-}; NOSELF=${3:-}
HERE=${0:A:h}; B=/Volumes/m5pro/bench/encryption; KS=$B/keystore; KBN=${KBUILD:-kbuild-ane2293}; KB=/Volumes/m5pro/bench/pr-verify/$KBN   # = the daily's kernel (check: uname -r on the Mac == $KB/kernel.release)
[ -s $KS/aurora-sep-keybag.bin ] && [ -s $KS/aurora-sep-refkey.bin ] || { echo "missing key store copies in $KS"; exit 1; }
REL=$(cat $KB/kernel.release)
IR=$B/initramfs-ftab-wdt2-fsck-v4-crypt-$LABEL-$(date +%Y%m%d-%H%M%S).cpio.gz     # "fsck-v" in the name: mk-next-test's NEXT_ROOT check
$HERE/build-initramfs.sh --kbuild $KB --keystore $KS --out $IR | tail -n 2
# the daily's cmdline words (daily-20261123-f42d76ae recipe) on top of mk-next-test's base; later words win (loglevel)
DAILYW=" quiet loglevel=3 logo.nologo vt.global_cursor_default=0 systemd.show_status=false udev.log_level=3 plymouth.enable=0 aurora.m5_controller_defaults=1 appledrm.fw27_3_edr=1 idle=nop arm64.nowfxt"
[ ${QUIET:-1} = 1 ] && EXTRA="$DAILYW$EXTRA"
export NEXT_M1N1=${NEXT_M1N1:-/Volumes/m5pro/out/aura/fastboot-silent-nh/aura.bin}
cd ~/Documents/GitHub/m5pro/m5pro-linux-re/tooling/pr-verify
env KBUILD=$KBN NEXT_LABEL=$LABEL NEXT_IR=$IR NEXT_EXTRA="$EXTRA" ${NOSELF:+NEXT_NOSELFTEST=1} python3 -I -B mk-next-test.py
echo "initramfs $IR  (kernel $REL; the module only loads into exactly that release)"
