#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build apple/prores-t6050-init.bin (APRI v1, T6050 layout) from a kernel tree.

The rows are not taken from macOS here: they are read from the GPL driver source
(drivers/media/platform/apple/prores/apple-prores-drv.c, arrays apr_t6050_aux_tunables,
apr_t6050_engine_tunables, apr_t6050_wrapper_tunables and apr_t6050_ctrl_tunables, added
upstream by aurora-silicon/linux #2055, commit 76af35c0b826). The container lets a kernel
whose driver has the T6050 variant but not the built-in rows (the J716s daily, 0c6bb36ed14a)
bind the engine without a new kernel: the driver's firmware override path takes it.

Layout (drivers/media/platform/apple/prores/t6041-apri.rst): "APRI", version 1, soc 0x6050,
4 blocks; block IDs 1..4 = SCODEC system (82), core (80), wrapper (62), SCODEC control (12);
each entry is offset, mask, value (u32 LE). 2,880 bytes.

Usage: mk-apri-t6050.py DRV_C OUT_BIN
       mk-apri-t6050.py --git TREE REV OUT_BIN     (reads the file at REV with git show)
The output is re-parsed with a Python copy of apr_parse_init() before it is written.
"""
import hashlib
import re
import struct
import subprocess
import sys

ARRAYS = [  # container order, block id = index + 1
    ("apr_t6050_aux_tunables", 82, 0x4000),
    ("apr_t6050_engine_tunables", 80, 0x4000),
    ("apr_t6050_wrapper_tunables", 62, 0x1000000),
    ("apr_t6050_ctrl_tunables", 12, 0x4000),
]
SIZE = 16 + 4 * 8 + sum(c for _, c, _ in ARRAYS) * 12


def rows(src, name):
    m = re.search(r"static const struct apr_tunable %s\[\] = \{(.*?)\n\};" % name, src, re.S)
    if not m:
        sys.exit("array %s not found" % name)
    body = m.group(1)
    out = []
    # Plain { off, mask, value } rows (the T6050 arrays as merged in 76af35c0b826).
    for a, b, c in re.findall(r"\{\s*(0x[0-9a-fA-F]+|\d+),\s*(0x[0-9a-fA-F]+),\s*(0x[0-9a-fA-F]+|\d+)\s*\}", body):
        out.append((int(a, 0), int(b, 0), int(c, 0)))
    if "APR_ROW(" in body:
        sys.exit("%s uses APR_ROW(); this script reads the plain-row form" % name)
    return out


def parse(data):
    """Python copy of apr_parse_init() for the T6050 layout."""
    assert len(data) == SIZE, len(data)
    magic, ver, soc, nblk = struct.unpack_from("<4sIII", data, 0)
    assert (magic, ver, soc, nblk) == (b"APRI", 1, 0x6050, 4)
    pos = 16
    blocks = []
    for i, (_, count, limit) in enumerate(ARRAYS):
        bid, n = struct.unpack_from("<II", data, pos)
        assert bid == i + 1 and n == count, (bid, n)
        pos += 8
        seen = set()
        blk = []
        for _ in range(n):
            off, mask, val = struct.unpack_from("<III", data, pos)
            assert off % 4 == 0 and off < limit and mask and not (val & ~mask) and off not in seen
            seen.add(off)
            blk.append((off, mask, val))
            pos += 12
        blocks.append(blk)
    assert pos == len(data)
    return blocks


def main():
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "--git":
        src = subprocess.run(["git", "-C", a[1], "show",
                              a[2] + ":drivers/media/platform/apple/prores/apple-prores-drv.c"],
                             check=True, capture_output=True, text=True).stdout
        out = a[3]
    elif len(a) == 2:
        src = open(a[0]).read()
        out = a[1]
    else:
        sys.exit(__doc__)
    data = bytearray(b"APRI" + struct.pack("<III", 1, 0x6050, len(ARRAYS)))
    want = []
    for i, (name, count, _) in enumerate(ARRAYS):
        r = rows(src, name)
        if len(r) != count:
            sys.exit("%s has %d rows, expected %d" % (name, len(r), count))
        want.append(r)
        data += struct.pack("<II", i + 1, count)
        for off, mask, val in r:
            data += struct.pack("<III", off, mask, val)
    assert parse(bytes(data)) == want
    with open(out, "wb") as f:
        f.write(data)
    print("%s %d bytes sha256 %s" % (out, len(data), hashlib.sha256(data).hexdigest()))


if __name__ == "__main__":
    main()
