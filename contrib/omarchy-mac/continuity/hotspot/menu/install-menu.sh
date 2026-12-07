#!/usr/bin/env bash
# install-menu.sh - add (or with --remove take out) the iPhone rows of the Omarchy menu: the block between
# ">>> omarchy-continuity" and "<<< omarchy-continuity" in ~/.config/omarchy/extensions/omarchy-menu.jsonc.
# Run as the desktop user. Keeps omarchy-menu.jsonc.before-continuity the first time. Idempotent.
#   install-menu.sh [--remove] [--file PATH]
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
F=${XDG_CONFIG_HOME:-$HOME/.config}/omarchy/extensions/omarchy-menu.jsonc
REMOVE=0
while [ $# -gt 0 ]; do case $1 in --remove) REMOVE=1; shift;; --file) F=$2; shift 2;; *) echo "unknown $1" >&2; exit 2;; esac; done
[ -f "$F" ] || { mkdir -p "$(dirname "$F")"; printf '{\n}\n' >"$F"; }
[ -e "$F.before-continuity" ] || cp -p "$F" "$F.before-continuity"
python3 -I - "$F" "$HERE/omarchy-menu-continuity.jsonc" "$REMOVE" <<'PY'
import re, sys
path, block_path, remove = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
s = open(path, encoding="utf-8").read()
# drop an earlier copy (and the comma line that introduced it)
s = re.sub(r"\n,?\n?[ \t]*// >>> omarchy-continuity.*?// <<< omarchy-continuity[^\n]*\n", "\n", s, flags=re.S)
if not remove:
    end = s.rstrip().rfind("}")
    head = s[:end].rstrip("\n")
    has_entries = re.search(r'"\s*:\s*\{', re.sub(r"//[^\n]*", "", head)) is not None
    s = head + ("\n,\n" if has_entries else "\n") + open(block_path, encoding="utf-8").read() + "}\n"
tmp = path + ".new"
open(tmp, "w", encoding="utf-8").write(s)
import os; os.replace(tmp, path)
PY
echo "$([ $REMOVE = 1 ] && echo removed from || echo installed in) $F"
