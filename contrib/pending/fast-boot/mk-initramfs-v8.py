#!/usr/bin/env python3
"""Build initramfs-ftab-wdt2-fsck-v8-<release> from v7 for ONE kernel release: a Thunderbolt and USB Ethernet
recovery link for the initramfs's dropbear (NOTES.md, v8).

  python3 -I -B mk-initramfs-v8.py --modules MODULES.tar.zst [--base v7.cpio.gz] [--out OUT.cpio.gz]

Adds lib/modules/<release>/{thunderbolt,thunderbolt_apple,thunderbolt_net}.ko (plus whatever their .modinfo
`depends=` pulls in) from the kernel build's modules tarball, /usr/sbin/m5-recovery-net (this directory), and two
lines in `init`: start it after dropbear, stop it before switch_root. Every other cpio entry is copied byte for byte
(the script checks that). Writes one file, deletes nothing.
"""
import argparse, gzip, hashlib, pathlib, re, subprocess, sys, zlib

HERE = pathlib.Path(__file__).resolve().parent
WANTED = ["thunderbolt", "thunderbolt_apple", "thunderbolt_net"]
ap = argparse.ArgumentParser()
ap.add_argument("--modules", required=True, type=pathlib.Path, help="modules-<release>.tar.zst of the kernel build")
ap.add_argument("--base", type=pathlib.Path,
                default=pathlib.Path("/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v7.cpio.gz"))
ap.add_argument("--out", type=pathlib.Path)
a = ap.parse_args()

m = re.fullmatch(r"modules-(.+)\.tar\.zst", a.modules.name)
if not m:
    raise SystemExit(f"{a.modules}: not a modules-<release>.tar.zst")
REL = m.group(1)
OUT = a.out or pathlib.Path(f"/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v8-{REL}.cpio.gz")

# ---- the modules and their dependency order -------------------------------------------------------------------
names = subprocess.run(["tar", "-tf", str(a.modules)], check=True, capture_output=True, text=True).stdout.split()
ko = {}
for n in names:
    if n.endswith(".ko") and f"/lib/modules/{REL}/kernel/" in n:
        ko[pathlib.PurePosixPath(n).stem.replace("-", "_")] = n

def module(name):
    if name not in ko:
        raise SystemExit(f"{name}.ko is not in {a.modules}")
    return subprocess.run(["tar", "-xOf", str(a.modules), ko[name]], check=True, capture_output=True).stdout

order, data = [], {}
def visit(name, stack=()):
    if name in data:
        return
    if name in stack:
        raise SystemExit(f"dependency loop: {stack + (name,)}")
    d = module(name)
    deps = re.search(rb"(?:^|\0)depends=([^\0]*)", d)
    for dep in filter(None, (deps.group(1).decode().split(",") if deps else [])):
        visit(dep.replace("-", "_"), stack + (name,))
    data[name] = d
    order.append(name)
for w in WANTED:
    visit(w)

# ---- cpio newc ------------------------------------------------------------------------------------------------
def parse(d):
    i, out = 0, []
    while i < len(d):
        if d[i:i+6] != b"070701":
            j = i
            while j < len(d) and d[j] == 0: j += 1
            if j == i: raise SystemExit(f"bad cpio magic at {i}")
            out.append(("raw", d[i:j])); i = j; continue
        f = [int(d[i+6+8*k:i+14+8*k], 16) for k in range(13)]
        size, nl = f[6], f[11]
        name = d[i+110:i+110+nl]
        al = (i + 110 + nl + 3) & ~3
        body = d[al:al+size]
        b = (al + size + 3) & ~3
        out.append(("ent", (f, name, body, d[i+110+nl:al], d[al+size:b])))
        i = b
    return out

def emit(items):
    o = bytearray()
    for k, p in items:
        if k == "raw": o += p; continue
        f, name, body, pad1, pad2 = p
        o += b"070701" + b"".join(b"%08X" % v for v in f) + name + pad1 + body + pad2
    return bytes(o)

def entry(ino, path, mode, body=b""):
    name = path.encode() + b"\0"
    f = [ino, mode, 0, 0, 2 if mode & 0o040000 else 1, 0, len(body), 0, 0, 0, 0, len(name), 0]
    pad1 = b"\0" * (((110 + len(name) + 3) & ~3) - 110 - len(name))
    pad2 = b"\0" * (((len(body) + 3) & ~3) - len(body))
    return ("ent", (f, name, body, pad1, pad2))

raw = gzip.open(a.base).read()
items = parse(raw)
assert emit(items) == raw, "round trip failed"
paths = {p[1][:-1].decode() for k, p in items if k == "ent"}
assert "lib" in paths and "usr/sbin" in paths and "lib/modules" not in paths, "unexpected base layout"
ino = max(p[0][0] for k, p in items if k == "ent") + 1

def sub(s, old, new):
    assert s.count(old) == 1, f"expected 1 x {old!r}, found {s.count(old)}"
    return s.replace(old, new)

script = (HERE / "m5-recovery-net").read_text()
script = sub(sub(script, "REL=@REL@", f"REL={REL}"), 'MODULES="@MODULES@"', f'MODULES="{" ".join(order)}"')

added = [entry(ino, "lib/modules", 0o040755), entry(ino + 1, f"lib/modules/{REL}", 0o040755)]
for n, name in enumerate(order):
    added.append(entry(ino + 2 + n, f"lib/modules/{REL}/{name}.ko", 0o100644, data[name]))
added.append(entry(ino + 2 + len(order), "usr/sbin/m5-recovery-net", 0o100755, script.encode()))

new_items, patched = [], False
for k, p in items:
    if k == "ent" and p[1] == b"TRAILER!!!\0":
        new_items += added
    if k == "ent" and p[1] == b"init\0":
        f, name, body, pad1, pad2 = p
        s = body.decode()
        s = sub(s, 'msg "debug: dropbear listening on the gadget link"\n',
                'msg "debug: dropbear listening on the gadget link"\n'
                '# v8: the Thunderbolt / USB Ethernet recovery link, in the background (m5-recovery-net)\n'
                '[ -x /usr/sbin/m5-recovery-net ] && /usr/sbin/m5-recovery-net &\n')
        s = sub(s, "            $BB killall dropbear 2>/dev/null\n",
                "            [ -x /usr/sbin/m5-recovery-net ] && /usr/sbin/m5-recovery-net stop\n"
                "            $BB killall dropbear 2>/dev/null\n")
        body = s.encode()
        f = list(f); f[6] = len(body)
        p = (f, name, body, pad1, b"\0" * (((len(body) + 3) & ~3) - len(body))); patched = True
    new_items.append((k, p))
assert patched and len(new_items) == len(items) + len(added), "init or trailer not found"
new = emit(new_items)
old_rest = [p for k, p in items if k == "ent" and p[1] != b"init\0"]
new_rest = [p for k, p in new_items if k == "ent" and p[1] != b"init\0" and p not in [x[1] for x in added]]
assert old_rest == new_rest, "other entries changed"
OUT.parent.mkdir(parents=True, exist_ok=True)
gz = gzip.compress(new, 9, mtime=0)
assert zlib.decompressobj(31).decompress(gz) == new
OUT.write_bytes(gz)
print(f"{OUT} {len(gz)} bytes sha256 {hashlib.sha256(gz).hexdigest()}  (release {REL}; modules {' '.join(order)};"
      f" init changed, {len(old_rest)} entries identical, {len(added)} added)")
