#!/usr/bin/env bash
# install.sh - put the AirDrop desktop integrations on the MacBook (or take them off), as root, from this checkout.
#   sudo contrib/omarchy-mac/airdrop/omarchy-airdrop-ui/install.sh --user NAME [--remove] [--no-reload] [--dry-run]
# Lays home/ over the user's home with install-item.sh (the rolo.airdrop plugin, the omarchy-airdrop-* helpers), then
# runs configure.sh: the bar entry in shell.json, the menu rows, the keys and the AirPlay window rule. Every edited file is copied to
# FILE.pre-airdrop first. --remove undoes the edits and removes the files. Needs the AirDrop service
# (../omarchy-airdrop) for anything to do; without it the widget shows "service not running".
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
OMAC=$(cd "$HERE/../.." && pwd)
USER_NAME=${SUDO_USER:-}; REMOVE=0; PASS=()
while [ $# -gt 0 ]; do
  case $1 in
    --user) USER_NAME=$2; shift 2;;
    --remove) REMOVE=1; shift;;
    --no-reload|--dry-run) PASS+=("$1"); shift;;
    -h|--help) sed -n '2,7p' "$0"; exit 0;;
    *) echo "unknown argument $1" >&2; exit 2;;
  esac
done
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ -n "$USER_NAME" ] && [ "$USER_NAME" != root ] || { echo "pass --user NAME (the desktop user)" >&2; exit 2; }

if [ $REMOVE = 1 ]; then
  "$HERE/configure.sh" --user "$USER_NAME" --undo "${PASS[@]}"
  "$OMAC/install-item.sh" --remove --user "$USER_NAME" airdrop/omarchy-airdrop-ui
  HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
  rmdir "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop/i18n" "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop/stub" \
        "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop/tests" "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop" 2>/dev/null || true
  exit 0
fi

"$OMAC/install-item.sh" --user "$USER_NAME" airdrop/omarchy-airdrop-ui
# Every path in home/ is new (nothing of Omarchy's is replaced), so the *.before-omarchy-mac copies install-item.sh leaves
# on a second install would only be our own older files; and the folders it makes belong to the desktop user.
HOME_DIR=$(getent passwd "$USER_NAME" | cut -d: -f6)
if [ -z "${DRY:-}" ]; then
  find "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop" -name '*.before-omarchy-mac' -delete 2>/dev/null || true
  find "$HOME_DIR/.local/bin" -maxdepth 1 -name 'omarchy-airdrop-*.before-omarchy-mac' -delete 2>/dev/null || true
  chown -R "$USER_NAME": "$HOME_DIR/.config/omarchy/plugins/rolo.airdrop"
fi
"$HERE/configure.sh" --user "$USER_NAME" "${PASS[@]}"
