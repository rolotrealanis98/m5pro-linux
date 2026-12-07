#!/usr/bin/env bash
# configure.sh - the config edits of omarchy-airdrop-ui (run by install.sh; safe to run again).
#   configure.sh --user NAME [--undo] [--no-reload] [--dry-run]
# Edits, each as one marked block (a block from an older version of this item is replaced), after copying the file to
# FILE.pre-airdrop (kept; never overwritten):
#   ~/.config/omarchy/shell.json                   {"id": "rolo.airdrop"} in the bar's right section, before the clock
#   ~/.config/omarchy/extensions/omarchy-menu.jsonc  AirDrop rows in Trigger > AirDrop, Share and Capture
#   ~/.config/hypr/bindings.lua                      Super+Ctrl+Alt+A, Super+Alt+A, Super+Ctrl+Alt+S, Super+Alt+C,
#                                                    Super+Ctrl+Alt+P (AirPlay receiver); and, as a second block,
#                                                    the window rule that opens UxPlay's window on the AirPlay workspace
# Then it tells the running shell to rescan plugins and reload its config, and Hyprland to reload (skipped with
# --no-reload, or when no session is running).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
USER_NAME=${SUDO_USER:-$(id -un)}; UNDO=0; RELOAD=1; DRY=0
while [ $# -gt 0 ]; do
  case $1 in
    --user) USER_NAME=$2; shift 2;;
    --undo) UNDO=1; shift;;
    --no-reload) RELOAD=0; shift;;
    --dry-run) DRY=1; shift;;
    -h|--help) sed -n '2,12p' "$0"; exit 0;;
    *) echo "unknown argument $1" >&2; exit 2;;
  esac
done
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6); [ -n "$HOME_DIR" ] || { echo "no user $USER_NAME" >&2; exit 1; }
UID_N=$(id -u "$USER_NAME")
ACTION=add; [ $UNDO = 1 ] && ACTION=remove

as_user() {
  if [ "$(id -u)" = 0 ] && [ "$USER_NAME" != root ]; then
    runuser -u "$USER_NAME" -- env HOME="$HOME_DIR" "$@"
  else
    "$@"
  fi
}

# The running session, found the way omarchy-restart-shell finds it (works from ssh too).
session_env() {
  local rt=/run/user/$UID_N sig
  [ -d "$rt/hypr" ] || return 1
  sig=$(command ls -t "$rt/hypr" | head -n1)
  echo "XDG_RUNTIME_DIR=$rt DBUS_SESSION_BUS_ADDRESS=unix:path=$rt/bus OMARCHY_PATH=${OMARCHY_PATH:-/usr/share/omarchy} HYPRLAND_INSTANCE_SIGNATURE=$sig PATH=$HOME_DIR/.local/bin:/usr/local/bin:/usr/bin:/usr/share/omarchy/bin"
}

edit() {  # edit KIND FILE [SNIPPET]: say what changed
  local kind=$1 file=$2 snippet=${3:-} out
  if [ $DRY = 1 ]; then echo "  would $ACTION $kind in $file"; return 0; fi
  if [ ! -e "$file" ] && [ "$kind" != menu ] && [ "$kind" != bindings ] && [ "$kind" != windows ]; then echo "  $file missing: $kind skipped"; return 0; fi
  # Run as the invoking user (root under install.sh): edit-config.py keeps each file's owner.
  if [ $ACTION = add ]; then out=$(python3 "$HERE/edit-config.py" "$kind" add "$file" ${snippet:+"$snippet"})
  else out=$(python3 "$HERE/edit-config.py" "$kind" remove "$file"); fi
  echo "  $kind: $out ($file)"
  case $out in added|updated|removed) CHANGED+=("$kind");; esac
}

CHANGED=()
CFG=$HOME_DIR/.config
echo "== omarchy-airdrop-ui configure ($ACTION) for $USER_NAME"
edit shell-json "$CFG/omarchy/shell.json"
edit menu "$CFG/omarchy/extensions/omarchy-menu.jsonc" "$HERE/snippets/menu-airdrop-ui-rows.jsonc"
edit bindings "$CFG/hypr/bindings.lua" "$HERE/snippets/bindings-airdrop-ui.lua"
edit windows "$CFG/hypr/bindings.lua" "$HERE/snippets/windows-airdrop-ui.lua"
if [ $ACTION = add ] && [ $DRY = 0 ]; then
  as_user chmod +x "$HOME_DIR/.local/bin/omarchy-airdrop-send" 2>/dev/null || true
fi

if [ $RELOAD = 1 ] && [ $DRY = 0 ] && [ ${#CHANGED[@]} -gt 0 ]; then
  if ENV=$(session_env); then
    for kind in "${CHANGED[@]}"; do
      case $kind in
        shell-json) as_user env $ENV bash -c 'omarchy-shell -q shell rescanPlugins; omarchy-shell -q shell reloadConfig' || true; echo "  shell: plugins rescanned, config reloaded";;
        bindings|windows)
          # The keys and the window rule are one file: one check, once. Hyprland may have noticed the edit itself;
          # reload only if the newest key does not match the file yet.
          [ -z "${HYPR_DONE:-}" ] || continue
          HYPR_DONE=1
          sleep 2
          have=$(as_user env $ENV bash -c 'hyprctl binds -j 2>/dev/null | jq "[.[] | select(.description == \"AirPlay receiver on or off\")] | length"' 2>/dev/null || echo 0)
          if { [ $ACTION = add ] && [ "${have:-0}" = 0 ]; } || { [ $ACTION = remove ] && [ "${have:-0}" != 0 ]; }; then
            as_user env $ENV hyprctl reload >/dev/null 2>&1 || true; echo "  hyprland: config reloaded"
          else
            echo "  hyprland: keys and window rule already $([ $ACTION = add ] && echo loaded || echo gone)"
          fi
          errs=$(as_user env $ENV hyprctl configerrors 2>/dev/null | tr -d '\n' || true)
          [ -z "$errs" ] || echo "  hyprland: config errors: $errs";;
        menu) echo "  menu: rows are read from the file as it changes";;
      esac
    done
  else
    echo "  no desktop session running: it picks the changes up at the next login"
  fi
fi
echo "done. Backups: FILE.pre-airdrop next to each edited file. Undo: configure.sh --user $USER_NAME --undo"
