#!/bin/bash
# test_scripts.sh: runs the omarchy-airdrop-* helper scripts against fakes (a stub service, a fake clipboard, panel,
# notifier and screenshot tool) in a scratch folder under $XDG_RUNTIME_DIR. Touches no desktop, no radio, no real clipboard.
#   tests/test_scripts.sh           (needs bash, jq, python3, GNU find/sed/date/realpath)
set -uo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
BIN=$HERE/home/.local/bin
STUB=$HERE/home/.config/omarchy/plugins/rolo.airdrop/stub/omarchy-airdrop-stub
S=$(mktemp -d --tmpdir="${XDG_RUNTIME_DIR:-$HOME/.cache}" airdrop-ui-test.XXXXXX) || exit 1
trap 'rm -rf "$S"' EXIT
mkdir -p "$S/bin" "$S/clip" "$S/shots"
export XDG_RUNTIME_DIR=$S                       # the stub's state and the helpers' scratch files land here
export OMARCHY_AIRDROP_CLI="python3 $STUB"
export OMASNAP_SCREENSHOT_DIR=$S/shots
export PATH="$S/bin:$BIN:$PATH"
LOG=$S/calls.log

# ---- fakes
cat >"$S/bin/omarchy-notification-send" <<'F'
#!/bin/sh
echo "notify: $*" >>"$FAKE_LOG"
F
cat >"$S/bin/omarchy-shell" <<'F'
#!/bin/sh
echo "shell: $*" >>"$FAKE_LOG"
[ "${FAKE_PANEL:-ok}" = ok ] && echo ok || echo "Target not found"
F
cat >"$S/bin/omarchy-menu-select" <<'F'
#!/bin/sh
echo "menu: $*" >>"$FAKE_LOG"
# the real one shows the glyph but returns "label<TAB>subtext"
head -n1 | cut -f2-
F
cat >"$S/bin/wl-paste" <<'F'
#!/bin/sh
case "$1" in
  --list-types) cat "$FAKE_CLIP/types" 2>/dev/null ;;
  --no-newline) shift; [ "$1" = --type ] && cat "$FAKE_CLIP/$(echo "$2" | tr / _)" ;;
  --type) cat "$FAKE_CLIP/$(echo "$2" | tr / _)" ;;
esac
F
cat >"$S/bin/omarchy-capture-screenshot" <<'F'
#!/bin/sh
echo "capture: $*" >>"$FAKE_LOG"
[ "${FAKE_SHOT:-1}" = 1 ] && { sleep 0.3; printf 'PNG' >"$OMASNAP_SCREENSHOT_DIR/screenshot-test.png"; }
exit 0
F
# the real CLI's name, for the Hyprland key that runs `omarchy-airdrop airplay toggle` by itself
printf '#!/bin/sh\nexec python3 "%s" "$@"\n' "$STUB" >"$S/bin/omarchy-airdrop"
chmod +x "$S/bin/"*
export FAKE_LOG=$LOG FAKE_CLIP=$S/clip

fail=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
has() { grep -qF -- "$1" "$LOG"; }
reset() { : >"$LOG"; rm -f "$S/clip/"*; }

printf 'hello\n' >"$S/a.txt"; printf 'world\n' >"$S/b b.txt"

# ---- toggle
reset
check "toggle: on" bash -c "omarchy-airdrop-toggle on"
check "toggle: state is receive" bash -c "[ \"\$($OMARCHY_AIRDROP_CLI status --json | jq -r .mode)\" = receive ]"
check "toggle: says so" has "receiving"
check "toggle: toggles off" bash -c "omarchy-airdrop-toggle; [ \"\$($OMARCHY_AIRDROP_CLI status --json | jq -r .mode)\" = off ]"
check "toggle: bad argument" bash -c "! omarchy-airdrop-toggle sideways 2>/dev/null"
OMARCHY_AIRDROP_CLI=/nonexistent omarchy-airdrop-toggle on; rc=$?
check "toggle: not installed -> 3" test $rc = 3

# ---- send
reset
omarchy-airdrop-send --to "Demo iPad" "$S/a.txt" "$S/b b.txt"; rc=$?
check "send --to: ok" test $rc = 0
check "send --to: says sent" has "AirDrop: sent"
check "send --to: recorded" bash -c "[ \"\$($OMARCHY_AIRDROP_CLI status --json | jq -r '.transfers[0].files | length')\" = 2 ]"
reset
omarchy-airdrop-send --to "Nobody" "$S/a.txt"; rc=$?
check "send --to unknown device -> 1" test $rc = 1
check "send --to unknown device: says not sent" has "not sent"
reset
omarchy-airdrop-send "$S/nope.txt"; rc=$?
check "send missing file -> 1" test $rc = 1
reset
FAKE_PANEL=ok omarchy-airdrop-send "$S/a.txt" "$S/b b.txt"; rc=$?
check "send via the panel: exit 0" test $rc = 0
check "send via the panel: asks rolo.airdrop sendFiles" has "shell: rolo.airdrop sendFiles"
check "send via the panel: paths are a JSON array" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e 'length == 2 and (.[1] | endswith(\"b b.txt\"))' >/dev/null"
reset
FAKE_PANEL=missing omarchy-airdrop-send "$S/a.txt"; rc=$?
check "send without the panel: falls back to the menu, sends to the first device" test $rc = 0
check "send without the panel: menu was shown" has "menu: Send 1 file(s) with AirDrop"
check "send without the panel: sent" has "AirDrop: sent"
reset
omarchy-airdrop-send --menu "$S/a.txt" >/dev/null; check "send --menu skips the panel" bash -c "! grep -q 'shell:' $LOG"

# ---- clipboard
reset
printf 'text/uri-list\nUTF8_STRING\n' >"$S/clip/types"
printf 'file://%s\r\nfile://%s/b%%20b.txt\r\nhttp://example.org/x\r\n' "$S/a.txt" "$S" >"$S/clip/text_uri-list"
omarchy-airdrop-clipboard; check "clipboard: copied files" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e 'length == 2 and (.[0] | endswith(\"a.txt\"))' >/dev/null"
reset
printf 'x-special/gnome-copied-files\n' >"$S/clip/types"
printf 'copy\nfile://%s\n' "$S/a.txt" >"$S/clip/x-special_gnome-copied-files"
omarchy-airdrop-clipboard; check "clipboard: gnome copied files" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e 'length == 1' >/dev/null"
reset
printf 'image/png\n' >"$S/clip/types"; printf '\x89PNGdata' >"$S/clip/image_png"
omarchy-airdrop-clipboard; check "clipboard: image becomes a .png" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e '.[0] | test(\"Clipboard .*\\\\.png$\")' >/dev/null"
reset
printf 'text/plain\n' >"$S/clip/types"; printf 'https://example.org/a?b=1&c=2' >"$S/clip/text_plain"
omarchy-airdrop-clipboard; check "clipboard: a link becomes a .webloc" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e '.[0] | endswith(\".webloc\")' >/dev/null"
f=$(grep -o 'sendFiles .*' "$LOG" | sed 's/^sendFiles //' | jq -r '.[0]')
check "clipboard: the webloc carries the address, escaped" bash -c "grep -q 'https://example.org/a?b=1&amp;c=2' '$f' && python3 -c \"import plistlib,sys; print(plistlib.load(open(sys.argv[1],'rb'))['URL'])\" '$f' | grep -qx 'https://example.org/a?b=1&c=2'"
reset
printf 'text/plain\n' >"$S/clip/types"; printf 'just some words\nsecond line' >"$S/clip/text_plain"
omarchy-airdrop-clipboard; check "clipboard: text becomes a .txt" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e '.[0] | endswith(\".txt\")' >/dev/null"
f=$(grep -o 'sendFiles .*' "$LOG" | sed 's/^sendFiles //' | jq -r '.[0]')
check "clipboard: the text is intact" bash -c "[ \"\$(cat '$f')\" = \$'just some words\nsecond line' ]"
reset
: >"$S/clip/types"
omarchy-airdrop-clipboard; rc=$?
check "clipboard: empty -> 1" test $rc = 1
reset
printf 'application/x-weird\n' >"$S/clip/types"
omarchy-airdrop-clipboard; rc=$?
check "clipboard: nothing sendable -> 1" test $rc = 1

# ---- screenshot
reset
FAKE_SHOT=1 omarchy-airdrop-screenshot region; rc=$?
check "screenshot: ok" test $rc = 0
check "screenshot: captures to a file" has "capture: region save"
check "screenshot: sends the new file" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e '.[0] | endswith(\"screenshot-test.png\")' >/dev/null"
rm -f "$S/shots/"*; reset
FAKE_SHOT=0 omarchy-airdrop-screenshot; rc=$?
check "screenshot: dismissed sends nothing" bash -c "test $rc = 0 && ! grep -q 'shell:' $LOG"
reset; printf 'PNG' >"$S/shots/old.png"; sleep 1; printf 'PNG' >"$S/shots/newer.png"
omarchy-airdrop-screenshot --last; check "screenshot --last: the newest" bash -c "grep -o 'sendFiles .*' $LOG | sed 's/^sendFiles //' | jq -e '.[0] | endswith(\"newer.png\")' >/dev/null"
check "screenshot: bad mode" bash -c "! omarchy-airdrop-screenshot sideways 2>/dev/null"

# ---- AirPlay receiver (stub) and the key that toggles it
CLI=($OMARCHY_AIRDROP_CLI)
ap_get() { "${CLI[@]}" airplay status --json | jq -r "$1"; }
reset
check "airplay: starts off" test "$(ap_get .mode)" = off
check "airplay: on" bash -c "${CLI[*]} airplay on >/dev/null"
check "airplay: on means ready, advertised, with a port" test "$(ap_get '[.mode, .status, .awdl, .lan, .port] | join(" ")')" = "on ready true true 7000"
check "airplay: the state file carries it" test "$("${CLI[@]}" status --json | jq -r .airplay.mode)" = on
check "airplay: status text" bash -c "${CLI[*]} airplay status | head -n1 | grep -q 'ready as'"
"${CLI[@]}" airplay toggle >/dev/null
check "airplay: toggle turns it off" test "$(ap_get .mode)" = off
check "airplay: on --json" bash -c "${CLI[*]} airplay on --json | jq -e '.ok == true and .state.airplay.mode == \"on\"' >/dev/null"
"${CLI[@]}" demo-airplay-pin 1234
check "airplay: a sender's code" test "$(ap_get '.pin + " " + .client.name')" = "1234 Demo iPhone"
"${CLI[@]}" demo-airplay-stream
check "airplay: mirroring" test "$(ap_get '.status + " " + (.peers | length | tostring) + " " + (.pin | tostring)')" = "streaming 1 null"
"${CLI[@]}" demo-airplay-ready
check "airplay: back to ready" test "$(ap_get .status)" = ready
"${CLI[@]}" airplay off >/dev/null
check "airplay: off" test "$(ap_get .mode)" = off
"${CLI[@]}" airplay sideways 2>/dev/null; rc=$?
check "airplay: bad argument -> 2" test $rc = 2
KEY=$(sed -n "s/^o.bind(\"SUPER + CTRL + ALT + P\".*, '\(.*\)')\$/\1/p" "$HERE/snippets/bindings-airdrop-ui.lua")
check "airplay key: the command is in the snippet" test -n "$KEY"
sh -c "$KEY"
check "airplay key: runs the toggle" test "$(ap_get .mode)" = on
sh -c "$KEY"
check "airplay key: toggles it off again" test "$(ap_get .mode)" = off
reset
"${CLI[@]}" demo-airplay-fail
sh -c "$KEY"
check "airplay key: a failed start is said, not swallowed" has "notify: -u normal AirPlay receiver failed: UxPlay is not installed"
check "airplay: a failed start leaves it off, with the reason" test "$(ap_get '.mode + " " + .error')" = "off UxPlay is not installed"
"${CLI[@]}" demo-reset

echo
[ $fail = 0 ] && echo "all passed" || { echo "FAILED"; exit 1; }
