#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# p10-psread.py [SAMPLES] [INTERVAL_MS] - read-only sampler of the T6050 CPU cores' and cluster power managers' PMGR
# power states (PMGR block 0, ADT devices mcpu0_*/mcpu1_*/pcpu_* at +0x00..+0x88, mcpm0/mcpm1/pcpm at +0x90..+0xa0).
# Reads /dev/mem only (O_RDONLY). Prints, per register, the (actual, target) state counts, and per cluster how often all
# six cores were power-gated at once and what the cluster power manager read in those samples.
# Run it pinned to a CPU of another cluster (taskset -c 13 for the M clusters, -c 1 for the P cluster): the reader's own
# core is always on, so its cluster never shows all six off.
import collections, mmap, os, struct, sys, time
N = int(sys.argv[1]) if len(sys.argv) > 1 else 400
IV = (int(sys.argv[2]) if len(sys.argv) > 2 else 5) / 1000
fd = os.open("/dev/mem", os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, 0x4000, mmap.MAP_SHARED, mmap.PROT_READ, offset=0x280600000)
clusters = {"mc0": ([f"mcpu0_{i}" for i in range(6)], "mcpm0"), "mc1": ([f"mcpu1_{i}" for i in range(6)], "mcpm1"),
            "pc": ([f"pcpu_{i}" for i in range(6)], "pcpm")}
names = [n for c in clusters.values() for n in c[0]] + [c[1] for c in clusters.values()]
cnt = {n: collections.Counter() for n in names}
alloff = collections.Counter(); alloff_cpm = {c: collections.Counter() for c in clusters}
for _ in range(N):
    v = {n: struct.unpack_from("<I", m, i * 8)[0] for i, n in enumerate(names)}
    for n in names:
        cnt[n][(v[n] >> 4) & 0xf, v[n] & 0xf] += 1
    for c, (cores, cpm) in clusters.items():
        if all((v[k] >> 4) & 0xf == 0 for k in cores):
            alloff[c] += 1
            alloff_cpm[c][(v[cpm] >> 4) & 0xf] += 1
    time.sleep(IV)
cpu = open("/proc/self/stat").read().rsplit(")", 1)[1].split()[36]
print(f"reader cpu {cpu}, {N} samples every {IV * 1000:.0f} ms; (actual,target):count")
for n in names:
    print(f"  {n:8} " + " ".join(f"a{a:x}t{t:x}:{c}" for (a, t), c in sorted(cnt[n].items())))
for c in clusters:
    print(f"  {c}: all six cores gated in {alloff[c]}/{N} samples; cluster manager actual state then: "
          + (" ".join(f"{a:x}:{k}" for a, k in sorted(alloff_cpm[c].items())) or "-"))
