#!/usr/bin/env python3
"""Repack finished test payloads with initramfs v6, everything else byte-identical.

A payload is m1n1 | bootargs | show-notch | Image.gz | dtb | initramfs (the initramfs is last), so the repack is the old
file up to the recorded initramfs offset plus the v6 initramfs. Refuses a payload whose tail is not exactly the v5 file.
v5's self-revert script cannot write the read-only ESP (a failing v5 test file loops instead of reverting); v6 can.

  python3 -I -B repack-v6.py OLD.bin [OLD2.bin ...]

For each OLD.bin (with OLD.bin.recipe.txt beside it) writes <label>-<date>-<sha8>.bin and its .recipe.txt next to it (the
recipe differs from the old one only in the name, size, sha256, the initramfs line and its hash, and the layout length),
appends the SHA256SUMS line, and prints "old -> new" with the sha256. Never overwrites or deletes anything.
"""
import hashlib, os, pathlib, re, sys
V5 = pathlib.Path("/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v5.cpio.gz")
V6 = pathlib.Path("/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v6.cpio.gz")
V5_SHA = "d9d88768b2e30ba03c38529d71f0fcede26a60bc770b9a4da02d152f09254461"
V6_SHA = "72d497c4e7fe7d482ab338badec0fb51df35f5e32454c7eeb78f3ef910ca126e"
sha = lambda b: hashlib.sha256(b).hexdigest()
v5, v6 = V5.read_bytes(), V6.read_bytes()
assert sha(v5) == V5_SHA and sha(v6) == V6_SHA, "initramfs v5/v6 hash mismatch"

def repack(old):
    old = pathlib.Path(old); rec = old.with_name(old.name + ".recipe.txt")
    blob, text = old.read_bytes(), rec.read_text()
    m = re.search(r"initramfs @(0x[0-9a-f]+)\+(0x[0-9a-f]+)", text)
    off, ln = int(m[1], 16), int(m[2], 16)
    assert sha(blob) == re.search(r"^sha256\s+(\S+)", text, re.M)[1], f"{old}: recipe sha256 does not match the file"
    assert ln == len(v5) and blob[off:] == v5, f"{old}: tail is not the v5 initramfs"
    new = blob[:off] + v6
    m2 = re.match(r"(.+)-(\d{8})-[0-9a-f]{8}\.bin$", old.name)
    out = old.with_name(f"{m2[1]}-{m2[2]}-{sha(new)[:8]}.bin")
    assert not out.exists(), f"{out} exists"
    t = text.replace(old.name, out.name).replace(sha(blob), sha(new)).replace("fsck-v5", "fsck-v6").replace(V5_SHA, V6_SHA)
    t = t.replace(f"size      {len(blob)} bytes", f"size      {len(new)} bytes")
    t = t.replace(f"initramfs @{m[1]}+{m[2]}", f"initramfs @{m[1]}+{len(v6):#x}")
    with open(out, "xb") as f: f.write(new)
    os.chmod(out, old.stat().st_mode & 0o777)
    with open(out.with_name(out.name + ".recipe.txt"), "x") as f: f.write(t)
    with open(old.with_name("SHA256SUMS"), "a") as f: f.write(f"{sha(new)}  {out.name}\n")
    print(f"{old.name}\t{out.name}\t{sha(new)}")

for p in sys.argv[1:]: repack(p)
