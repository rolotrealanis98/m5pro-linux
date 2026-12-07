#!/bin/bash
# run.sh: start the harness in a private headless sway (software rendering, own runtime dir and D-Bus), screenshot it, stop it.
#   run.sh up                  start sway and the harness; prints the Wayland socket
#   run.sh shot FILE.png       screenshot the whole output
#   run.sh ipc TARGET METHOD [ARG...]   call the harness shell's IPC (e.g. rolo.airdrop open)
#   run.sh stub ARGS...        run the plugin's stub service CLI against the harness's own state
#   run.sh log                 what the fake notify / file chooser / show-in-folder commands were asked
#   run.sh down                stop both
# Run as the desktop user. Everything lives under $XDG_RUNTIME_DIR/airdrop-ui-harness, and the harness never uses the live
# session's runtime dir, bus or compositor (a second portal on the live runtime dir once took over its document-portal mount).
# The file chooser, notification sender and folder opener are fakes in $W/bin, first on the harness's PATH.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
LIVE=${XDG_RUNTIME_DIR:?}
W=$LIVE/airdrop-ui-harness
RT=$W/rt
PLUGIN=${AIRDROP_PLUGIN_DIR:-$HOME/.config/omarchy/plugins/rolo.airdrop}
mkdir -p "$W/cfg" "$W/bin" "$RT" && chmod 700 "$RT"
cmd=${1:-}; shift || true

fakes() {
  cat >"$W/bin/omarchy-file-select" <<FAKE
#!/bin/sh
echo "omarchy-file-select \$*" >>"$W/fake.log"
cat "$W/files.txt" 2>/dev/null
[ -s "$W/files.txt" ]
FAKE
  cat >"$W/bin/omarchy-notification-send" <<FAKE
#!/bin/sh
echo "omarchy-notification-send \$*" >>"$W/fake.log"
FAKE
  cat >"$W/bin/omarchy-airdrop-show-in-folder" <<FAKE
#!/bin/sh
echo "omarchy-airdrop-show-in-folder \$*" >>"$W/fake.log"
FAKE
  chmod +x "$W/bin/"*
}

case $cmd in
up)
  [ -f "$W/sway.pid" ] && kill -0 "$(cat "$W/sway.pid")" 2>/dev/null && { echo "already up: $(cat "$W/display")"; exit 0; }
  # The harness folder must look like the Omarchy shell folder for qs.Commons / qs.Ui.
  cp -f "$HERE/shell.qml" "$W/cfg/shell.qml"
  for d in Commons Ui services; do ln -sfn "${OMARCHY_PATH:-/usr/share/omarchy}/shell/$d" "$W/cfg/$d"; done
  fakes
  cat >"$W/sway.conf" <<CONF
output HEADLESS-1 resolution 3456x2234 scale 2
default_border none
CONF
  rm -f "$W/display"
  ( env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE -u DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR="$RT" \
      WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 \
      sway -c "$W/sway.conf" >"$W/sway.log" 2>&1 & echo $! >"$W/sway.pid" )
  for _ in $(seq 1 50); do
    d=$(cd "$RT" && command ls -d wayland-[0-9]* 2>/dev/null | grep -v '\.lock$' | head -n1)
    [ -n "$d" ] && [ -S "$RT/$d" ] && break; sleep 0.2
  done
  [ -n "${d:-}" ] || { echo "sway did not start; see $W/sway.log" >&2; exit 1; }
  echo "$d" >"$W/display"
  ( env -u HYPRLAND_INSTANCE_SIGNATURE -u DBUS_SESSION_BUS_ADDRESS XDG_RUNTIME_DIR="$RT" WAYLAND_DISPLAY="$d" PATH="$W/bin:$PATH" \
      QT_QUICK_BACKEND=software QS_NO_RELOAD_POPUP=1 QS_DISABLE_CRASH_HANDLER=1 QS_DISABLE_FILE_WATCHER=1 \
      AIRDROP_PLUGIN_DIR="$PLUGIN" AIRDROP_BACKEND="${AIRDROP_BACKEND:-stub}" \
      dbus-run-session -- quickshell -n -p "$W/cfg" >"$W/qs.log" 2>&1 & echo $! >"$W/qs.pid" )
  sleep 4
  echo "up: $d (logs: $W/sway.log $W/qs.log)"
  ;;
shot)
  d=$(cat "$W/display") || exit 1
  XDG_RUNTIME_DIR="$RT" WAYLAND_DISPLAY=$d grim "${1:?file}" && echo "$1"
  ;;
ipc)
  d=$(cat "$W/display") || exit 1
  XDG_RUNTIME_DIR="$RT" WAYLAND_DISPLAY=$d quickshell ipc -p "$W/cfg" call -- "$@"
  ;;
stub)
  XDG_RUNTIME_DIR="$RT" python3 "$PLUGIN/stub/omarchy-airdrop-stub" "$@"
  ;;
files)  # files FILE... : what the fake file chooser will pick
  printf '%s\n' "$@" >"$W/files.txt"
  ;;
log) cat "$W/fake.log" 2>/dev/null ;;
down)
  [ -f "$W/qs.pid" ] && pkill -P "$(cat "$W/qs.pid")" 2>/dev/null; pkill -f "quickshell -n -p $W/cfg" 2>/dev/null
  [ -f "$W/sway.pid" ] && kill "$(cat "$W/sway.pid")" 2>/dev/null
  rm -f "$W/sway.pid" "$W/qs.pid" "$W/display"; echo down
  ;;
*) sed -n '2,11p' "$0"; exit 2 ;;
esac
