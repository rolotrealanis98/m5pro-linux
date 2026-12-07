#!/usr/bin/env python3
"""edit-config.py: the three config edits of omarchy-airdrop-ui, each added and removed by one marked block.

  edit-config.py shell-json add|remove FILE          the bar entry {"id": "rolo.airdrop"}, before the clock
  edit-config.py menu add|remove FILE SNIPPET        rows in the Omarchy menu extension (JSONC)
  edit-config.py bindings add|remove FILE SNIPPET    keys in the Hyprland Lua bindings

Every command first copies FILE to FILE.pre-airdrop if that copy does not exist yet. A second `add` changes nothing.
Prints one line saying what it did ("added", "removed", "unchanged"). Exit 1 on a file that would be left invalid.
"""
import json
import os
import re
import shutil
import sys

MARK = "omarchy-airdrop-ui"
ID = "rolo.airdrop"


def keep_owner(path, like):
    # Run as root by install.sh: the file stays the desktop user's.
    if os.geteuid() == 0 and os.path.exists(like):
        st = os.stat(like)
        os.chown(path, st.st_uid, st.st_gid)


def backup(path):
    bak = path + ".pre-airdrop"
    if os.path.exists(path) and not os.path.exists(bak):
        shutil.copy2(path, bak)
        keep_owner(bak, path)


def write_keep_mode(path, text):
    mode = os.stat(path).st_mode & 0o7777 if os.path.exists(path) else 0o644
    tmp = path + ".airdrop-new"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    keep_owner(tmp, path if os.path.exists(path) else os.path.dirname(path))
    os.replace(tmp, path)


# ---------------------------------------------------------------- shell.json
def layout_sections(cfg):
    return cfg.get("bar", {}).get("layout", {})


def has_entry(cfg):
    return any(isinstance(e, dict) and e.get("id") == ID for entries in layout_sections(cfg).values() for e in entries)


def shell_json(action, path):
    text = open(path, encoding="utf-8").read()
    cfg = json.loads(text)
    if action == "add":
        if has_entry(cfg):
            return "unchanged"
        right = cfg.setdefault("bar", {}).setdefault("layout", {}).setdefault("right", [])
        at = next((i for i, e in enumerate(right) if isinstance(e, dict) and e.get("id") == "omarchy.clock"), len(right))
        right.insert(at, {"id": ID})
    else:
        if not has_entry(cfg):
            return "unchanged"
        for name, entries in layout_sections(cfg).items():
            layout_sections(cfg)[name] = [e for e in entries if not (isinstance(e, dict) and e.get("id") == ID)]
    backup(path)
    out = json.dumps(cfg, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    json.loads(out)
    write_keep_mode(path, out)
    return "added" if action == "add" else "removed"


# ---------------------------------------------------------------- shared block handling
def block_re(comment_prefix):
    # The block, with the separator line before it, from its first marker line to its last.
    return re.compile(
        r"\n,?[ \t]*\n?[ \t]*" + re.escape(comment_prefix) + r" >>> " + MARK + r".*?" + re.escape(comment_prefix) + r" <<< " + MARK + r"[ \t]*\n",
        re.S,
    )


def strip_jsonc(text):
    lines = [ln for ln in text.split("\n") if not ln.lstrip().startswith("//")]
    body = "\n".join(lines)
    return re.sub(r",(\s*[}\]])", r"\1", body)


# ---------------------------------------------------------------- menu extension
def menu(action, path, snippet):
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else "{\n}\n"
    present = (">>> " + MARK) in text
    if action == "add":
        if present:
            return "unchanged"
        rows = open(snippet, encoding="utf-8").read().rstrip("\n")
        end = text.rindex("}")
        body = re.sub(r"(?m)^[ \t]*//[^\n]*", "", text[:end]).rstrip()
        sep = "" if body.endswith(("{", ",")) else ","
        new = text[:end].rstrip() + "\n" + sep + "\n" + rows + "\n" + text[end:]
    else:
        if not present:
            return "unchanged"
        new = block_re("//").sub("\n", text, count=1)
    json.loads(strip_jsonc(new))  # a file that would not parse is never written
    if os.path.exists(path):
        backup(path)
    write_keep_mode(path, new)
    return "added" if action == "add" else "removed"


# ---------------------------------------------------------------- Lua bindings
def bindings(action, path, snippet):
    text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
    present = (">>> " + MARK) in text
    if action == "add":
        if present:
            return "unchanged"
        block = open(snippet, encoding="utf-8").read().rstrip("\n")
        new = text.rstrip("\n") + "\n\n" + block + "\n"
    else:
        if not present:
            return "unchanged"
        new = re.sub(r"\n*--[ ]>>> " + MARK + r".*?--[ ]<<< " + MARK + r"[ \t]*\n", "\n", text, count=1, flags=re.S)
        new = new.rstrip("\n") + "\n"
    if os.path.exists(path):
        backup(path)
    write_keep_mode(path, new)
    return "added" if action == "add" else "removed"


def main(argv):
    try:
        kind, action, path = argv[1], argv[2], argv[3]
        if action not in ("add", "remove"):
            raise IndexError
        if kind == "shell-json":
            print(shell_json(action, path))
        elif kind == "menu":
            print(menu(action, path, argv[4] if action == "add" else None))
        elif kind == "bindings":
            print(bindings(action, path, argv[4] if action == "add" else None))
        else:
            raise IndexError
    except IndexError:
        sys.stderr.write(__doc__)
        return 2
    except (OSError, ValueError) as err:
        sys.stderr.write("edit-config: %s: %s\n" % (path, err))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
