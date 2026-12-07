#!/usr/bin/env bash
# bt-run-tests.sh - every test of the Bluetooth/Wi-Fi continuity items (pairing, notifications, calls, messages,
# hotspot). No Bluetooth, no network change: fake BlueZ/obexd/PipeWire telephony/notification services on a private
# D-Bus (dbus-run-session), shims for nmcli, pactl, pw-dump, pw-loopback, wpctl, fuzzel.
# Needs bash, python3, python-gobject, dbus. On the MacBook or in an Arch Linux ARM container:
#   contrib/omarchy-mac/continuity/bt-run-tests.sh
# Scratch files go to $TEST_TMP (default: $XDG_RUNTIME_DIR/continuity-tests, else ~/.cache/continuity-tests).
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
OWN_TMP=0
[ -n "${TEST_TMP:-}" ] || { TEST_TMP=${XDG_RUNTIME_DIR:-$HOME/.cache}/continuity-tests; OWN_TMP=1; }
export TEST_TMP
mkdir -p "$TEST_TMP"
fail=0
run() { echo "== $*"; "$@" || { fail=1; echo "FAILED: $*"; }; }
for t in notifications/tests/test_protocol.py calls/tests/test_logic.py messages/tests/test_bmessage.py \
         hotspot/tests/test_hotspot.py; do
  run python3 -I -W ignore::ResourceWarning "$HERE/$t"
done
for t in pairing notifications calls messages; do
  run dbus-run-session -- python3 -I -W ignore::ResourceWarning "$HERE/$t/tests/test_dbus.py"
done
[ $OWN_TMP = 1 ] && rm -rf "$TEST_TMP"
[ $fail = 0 ] && echo "all continuity Bluetooth tests passed" || echo "SOME TESTS FAILED"
exit $fail
