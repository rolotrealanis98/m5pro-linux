#!/bin/bash
# Switch the GPU desktop session's Mesa to the 2026-12-03 aurora-wip tree, or back. Run as root ON THE MACBOOK:
#   sudo bash apply.sh            install session.env.wip-20261203 as /etc/mesa-aurora/session.env
#   sudo bash apply.sh --rollback put back the session.env that was there before (the tip-hwrq6 RT file, or an older one)
#   sudo bash apply.sh --check    say which tree the file and the running Hyprland use
# Either way the change takes effect at the next login (log out and in); nothing restarts here.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
TREE=/opt/mesa-aurora-20261203-wip2
COMMIT=c8361db832ec347957981b861caf1bb281344fdf
NEW=$here/session.env.wip-20261203
ENV=/etc/mesa-aurora/session.env
# The file this script replaced, whichever of the accepted "from" states it was; --rollback restores it.
PREV=/etc/mesa-aurora/session.env.pre-wip-20261203
# Accepted "from" states:
# sha256 of session.env.rt-20261125-tip-hwrq6 (the live file 2026-11-25 to 2026-12-03, installed by this script's previous version)
HWRQ6_SHA=2eaa38a076dd6a65cd75c033071e9dbb63d9e0cf6666645299a7d9af469c131d
# sha256 of the 2026-11-17 native session.env (contrib/omarchy-mac/mesa-aurora-side-by-side/session.env.native-20261117)
NATIVE_SHA=755c992dacee356711f429c1c8106f0641702babc267850e84d4bc5af677af50
# sha256 of session.env.rt-20261124-tip-hwrq4b as installed 2026-11-24 (the previous version of this switch)
HWRQ4B_SHA=db0cf6b9aa69321899a3540eb2660aaef7a036091ddf48201b6fd97cb9fab070
# sha256 of that file plus the static TLS workaround (GLIBC_TUNABLES=glibc.rtld.optional_static_tls=4096): the live
# file since 2026-11-25 06:59 and this folder's session.env.rt-20261124-tip-hwrq4b now
HWRQ4B_TLS_SHA=cf25502b7294f206e30098f2d0441e89595c70ef1eaa10ad04b2a1125eca60c2
USER_NAME=${SESSION_USER:-rolo}

check() {
  echo "session.env: $(sha256sum $ENV | cut -c1-16) -> $(sed -n 's/^LD_LIBRARY_PATH=//p' $ENV)"
  local p; p=$(pgrep -x Hyprland || true)
  [ -n "$p" ] && echo "Hyprland pid $p: $(tr '\0' '\n' </proc/$p/environ | grep -E '^(LD_LIBRARY_PATH|ASAHI_M5_NATIVE_RT|GLIBC_TUNABLES)=' | tr '\n' ' ')"
  return 0
}
vars() { sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' "$1" | sort -u; }
# The user manager (lingering) keeps imported variables across logins, and hypr-gpu-session only imports what the new
# file sets: drop the variables the old file set and the new one does not (the RT switches when going back to the native
# file, GLIBC_TUNABLES when leaving the tip-hwrq4b TLS workaround file).
unset_dropped() { # OLD NEW
  local gone uid; gone=$(comm -23 <(vars "$1") <(vars "$2") | tr '\n' ' ')
  [ -n "${gone// }" ] || return 0
  uid=$(id -u "$USER_NAME" 2>/dev/null) || return 0
  [ -S /run/user/$uid/bus ] || return 0
  # shellcheck disable=SC2086
  runuser -u "$USER_NAME" -- env XDG_RUNTIME_DIR=/run/user/$uid systemctl --user unset-environment $gone || true
  echo "unset in $USER_NAME's user manager: $gone"
}

case "${1:-}" in
  --check) check ;;
  --rollback)
    [ -f $PREV ] || { echo "no $PREV: nothing to roll back to" >&2; exit 1; }
    cur=$(mktemp); cp $ENV "$cur"
    install -m 644 $PREV $ENV
    unset_dropped "$cur" $ENV; rm -f "$cur"
    echo "restored $ENV from $PREV; log out and in"; check ;;
  "")
    [ -f $TREE/MESA_COMMIT ] && [ "$(cat $TREE/MESA_COMMIT)" = $COMMIT ] || { echo "$TREE missing or not $COMMIT" >&2; exit 1; }
    LD_LIBRARY_PATH=$TREE/lib ldd $TREE/lib/libvulkan_asahi.so $TREE/lib/libgallium-*.so | grep -q "not found" && { echo "libraries do not resolve" >&2; exit 1; }
    if cmp -s $NEW $ENV; then echo "already installed"; check; exit 0; fi
    cur=$(sha256sum $ENV | cut -d' ' -f1)
    case $cur in
      $HWRQ6_SHA) from="the tip-hwrq6 ray tracing file" ;;
      $NATIVE_SHA) from="the 2026-11-17 native file" ;;
      $HWRQ4B_SHA) from="the tip-hwrq4b ray tracing file" ;;
      $HWRQ4B_TLS_SHA) from="the tip-hwrq4b ray tracing file with the static TLS workaround" ;;
      *) echo "$ENV is not one of the accepted files (tip-hwrq6 RT, 2026-11-17 native, tip-hwrq4b RT, tip-hwrq4b RT + TLS workaround; it is $cur); not touching it" >&2; exit 1 ;;
    esac
    [ -e $PREV ] && ! cmp -s $ENV $PREV && { echo "$PREV exists and differs; not overwriting" >&2; exit 1; }
    cp -p $ENV $PREV
    install -m 644 $NEW $ENV
    install -m 644 $NEW /etc/mesa-aurora/$(basename $NEW)
    unset_dropped $PREV $ENV
    echo "installed $(basename $NEW) as $ENV (previous file, $from, saved as $PREV); log out and in"; check ;;
  *) sed -n 2,6p "$0"; exit 2 ;;
esac
