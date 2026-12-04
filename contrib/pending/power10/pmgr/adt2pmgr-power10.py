#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate the T6050 PMGR power-domain inventory from the runtime ADT.

Names only: domain name, PMGR block, register offset, parents and the
ADT's SoC-level flags. No per-unit data (no serials, calibration or
tunables) is read or written.

Inputs
  ADT          runtime ADT binary of the J716s (iBoot-patched tree)
  BASE_DTS     the kernel's merged device tree (dtc -I dts -O dts of the
               preprocessed .t6050-j716s.dtb.dts.tmp), labels kept
  --boot-state JSON {label: PS register value at handover} (optional)
  --genpd      pm_genpd_summary of a running boot (optional)

Outputs (in --out)
  t6050-pmgr-adt.dtsi   every pwrstate the ADT lists that the base tree
                        does not describe, status "disabled" (inert)
  pmgr-review.csv       one row per ADT device with a gating category
  pmgr-review-summary.txt  counts per category

Derived from m1n1 proxyclient/tools/pmgr_adt2dt.py (MIT) by way of
omarchy-m5 scripts/adt2pmgr.py: same CPU-complex and SMC-I2C exclusions.
"""
import argparse
import csv
import os
import collections
import json
import pathlib
import re
import sys

M1N1 = pathlib.Path(os.environ.get("M1N1_PROXYCLIENT",
                                   pathlib.Path.home() / "Documents/GitHub/m5pro/upstream/m1n1/proxyclient"))
sys.path.insert(0, str(M1N1))
from m1n1 import adt  # noqa: E402

CPU_COMPLEX = re.compile(r"^[mpe]cp[um]\d*(_\d+)?$")
SMC_OWNED = re.compile(r"^smc_i2cm\d+$")

# Name families whose block a coprocessor or firmware owns, or that the
# boot path and the always-on side need. Gating them is a review item,
# not a candidate, even when Linux has no driver for them.
FIRMWARE_FAMILIES = [
    (r"^(aop|aon|smc|sep|pmp|spmi|nub|sio|ans|sbr|ap_tmm|sptm|gfx|afr|gpx|"
     r"dcp|disp|dispext|ane|isp|avd|ave|venc|jpg|msr|scodec|atc|cio|acio|"
     r"apcie|pcie|aphy|usb|dart|mca|amcc|dcs|fab|afi|afc|soc|aic|pms|"
     r"ecpm|pcpm|mcpm|mtp|kbd|spu|uart|i2c|spi|gpio|pwm|dpe|sram|ptd|mem|"
     r"cpm|acc|trace|dbg|cs|cpu|clp|ioa|sbs|lpdp|dptx|hdmi|dprx|mipi|"
     r"bluetooth|wlan|ps_|pmgr|tmm|tvm)", "family"),
]
COPROC = re.compile(r"^(aop|smc|sep|pmp|sio|ans|ane|isp|dcp|dispext|disp\d|gfx|afr|gpx|"
                    r"avd|ave|venc|mtp|scodec|spu)")
BUS = re.compile(r"^(fab|afi|afc|amcc|dcs|soc|aic|cs|dbg|trace|ptd|sbr|ioa|mem|sram|nub|spmi|pms)")
IO = re.compile(r"^(atc|cio|acio|apcie|pcie|aphy|usb|dart|mca|i2c|spi|uart|gpio|pwm|lpdp|dptx|hdmi|dprx|mipi|jpg|msr|kbd)")


def linux_sees_active(value: int) -> bool:
    """Mirror of Linux's apple_pmgr_ps_is_active()."""
    actual, target = value >> 4 & 0xF, value & 0xF
    return actual == 0xF or (target == 0xF and bool(value & (1 << 28)))


def parse_base(path: pathlib.Path):
    """(block address, offset) -> (label, status, name) from a merged DTS."""
    text = path.read_text()
    out = {}
    labels = set(re.findall(r"^\s*([A-Za-z_][\w]*):\s", text, re.M))
    blocks = {}
    # Walk power-management@ADDR { ... power-controller@OFF { ... } ... }
    for m in re.finditer(r"(?:(\w+):\s+)?power-management@([0-9a-f]+)\s*\{", text):
        blabel, baddr = m.group(1), int(m.group(2), 16)
        depth, i = 1, m.end()
        while depth and i < len(text):
            c = text[i]
            depth += (c == "{") - (c == "}")
            i += 1
        body = text[m.end():i - 1]
        blocks[baddr] = blabel
        for n in re.finditer(r"(?:(\w+):\s+)?power-controller@([0-9a-f]+)\s*\{", body):
            d2, j = 1, n.end()
            while d2 and j < len(body):
                c = body[j]
                d2 += (c == "{") - (c == "}")
                j += 1
            nb = body[n.end():j - 1]
            st = re.search(r'status\s*=\s*"(\w+)"', nb)
            lb = re.search(r'label\s*=\s*"([^"]+)"', nb)
            # nested children are rare; only the outer node counts
            out[(baddr, int(n.group(2), 16))] = (
                n.group(1), st.group(1) if st else "okay", lb.group(1) if lb else "")
    return out, blocks, labels


def parse_genpd(path):
    if not path:
        return {}
    res, cur = {}, None
    for line in pathlib.Path(path).read_text().splitlines()[3:]:
        if not line.strip():
            continue
        if not line.startswith(" "):
            f = line.split()
            cur = f[0]
            res[cur] = {"status": f[1], "devices": []}
        elif cur and line.startswith("    ") and not line.startswith("     " * 8):
            f = line.split()
            if f and ("." in f[0] or f[0].startswith("genpd:")):
                res[cur]["devices"].append(f[0] + ":" + (f[1] if len(f) > 1 else ""))
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("adt", type=pathlib.Path)
    ap.add_argument("base_dts", type=pathlib.Path)
    ap.add_argument("--boot-state", type=pathlib.Path)
    ap.add_argument("--genpd", type=pathlib.Path)
    ap.add_argument("--out", type=pathlib.Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    boot = json.loads(args.boot_state.read_text()) if args.boot_state else {}
    genpd = parse_genpd(args.genpd)
    base, base_blocks, base_labels = parse_base(args.base_dts)

    dt = adt.load_adt(args.adt.read_bytes())
    pmgr = dt["/arm-io/pmgr"]
    dev_by_id = {dt.pmgr_dev_get_id(d): d for d in pmgr.devices}

    def where(d):
        return dt.pmgr_dev_get_block(d)[0], dt.pmgr_dev_get_offset(d)

    # Labels: the base tree's where it describes the domain, else ps_<name>.
    label_of = {}
    for d in pmgr.devices:
        if d.flags.no_ps:
            continue
        b, o = where(d)
        if (b, o) in base and base[(b, o)][0]:
            label_of[dt.pmgr_dev_get_id(d)] = base[(b, o)][0]
        else:
            lab = "ps_" + d.name.lower()
            if lab in base_labels:
                lab += "_adt"
            label_of[dt.pmgr_dev_get_id(d)] = lab

    rows, emit = [], collections.defaultdict(list)
    unresolved = set()
    for d in sorted(pmgr.devices, key=lambda x: (x.flags.no_ps, dt.pmgr_dev_get_id(x))):
        did = dt.pmgr_dev_get_id(d)
        name = d.name.lower()
        parents = [p for p in dt.pmgr_dev_get_parents(d) if p]
        pnames = []
        for p in parents:
            pd = dev_by_id.get(p)
            if pd is None or pd.flags.no_ps:
                unresolved.add(p)
                pnames.append(f"#{p}")
            else:
                pnames.append(pd.name.lower())
        flags = [k for k in ("critical", "notify_pmp", "perf", "on") if getattr(d.flags, k)]
        row = {"id": did, "name": name, "flags": "|".join(flags), "parents": " ".join(pnames)}
        if d.flags.no_ps:
            row.update(block="", offset="", category="no-ps (clock or virtual)")
            rows.append(row)
            continue
        b, o = where(d)
        row["block"], row["offset"] = f"{b:#x}", f"{o:#x}"
        st = boot.get(name)
        row["boot_state"] = f"{st:#010x}" if st is not None else ""
        row["boot_active"] = "" if st is None else ("on" if linux_sees_active(st) else "off")
        g = genpd.get(name) or genpd.get(name.replace("_", "-"))
        row["live_genpd"] = g["status"] if g else ""
        row["live_devices"] = " ".join(g["devices"]) if g else ""
        desc = base.get((b, o))
        row["base_label"] = desc[0] if desc else ""
        row["base_status"] = desc[1] if desc else ""

        if CPU_COMPLEX.match(name):
            cat = "skip: CPU complex (cores and their CPMs belong to the CPUs)"
        elif SMC_OWNED.match(name):
            cat = "skip: SMC-owned I2C master"
        elif desc:
            cat = "described" + ("" if desc[1] == "okay" else " (disabled)")
        elif d.flags.critical:
            cat = "keep: ADT critical"
        elif row["boot_active"] == "off":
            cat = "off at handover: nothing to gate"
        elif COPROC.match(name):
            cat = "review: coprocessor or firmware block"
        elif BUS.match(name):
            cat = "review: fabric, memory or bus"
        elif IO.match(name):
            cat = "candidate: I/O block without a Linux user"
        else:
            cat = "candidate: other block without a Linux user" if row["boot_active"] == "on" \
                else "unknown: no handover state"
        if cat.startswith("candidate") and row["boot_active"] == "":
            cat = "unknown: no handover state"
        row["category"] = cat
        rows.append(row)

        if desc or CPU_COMPLEX.match(name) or SMC_OWNED.match(name):
            continue
        node = [f"\t{label_of[did]}: power-controller@{o:x} {{",
                '\t\tcompatible = "apple,t6050-pmgr-pwrstate", "apple,t8103-pmgr-pwrstate";',
                f"\t\treg = <{o:#x} 4>;",
                f'\t\tlabel = "{name}";',
                "\t\t#power-domain-cells = <0>;",
                "\t\t#reset-cells = <0>;"]
        if d.flags.critical:
            node.append("\t\tapple,always-on;")
        refs = [f"<&{label_of[p]}>" for p in parents if p in label_of]
        if refs:
            node.append(f"\t\tpower-domains = {', '.join(refs)};")
        node.append(f'\t\t/* ADT id {did}{", " + "|".join(flags) if flags else ""}; '
                    f'{row["category"]} */')
        node.append('\t\tstatus = "disabled";')
        node.append("\t};")
        emit[b].append((o, "\n".join(node)))

    hdr = [
        "// SPDX-License-Identifier: GPL-2.0+ OR MIT",
        "/*",
        " * T6050 PMGR power domains the J716s ADT lists and the hand-written trees",
        " * do not describe yet. GENERATED by adt2pmgr-power10.py from the runtime",
        " * ADT: names, offsets, parents and the ADT's critical flag only.",
        " *",
        " * Every node is disabled: including this file changes nothing. A board or",
        " * a test tree enables a domain after review (pmgr-review.csv). The CPU",
        " * complex (mcpu/pcpu/mcpm/pcpm) and the SMC's I2C masters are left out on",
        " * purpose; so is everything the base tree already describes.",
        " */",
        "",
    ]
    body = []
    newblocks = []
    for b in sorted(emit):
        lab = base_blocks.get(b)
        if not lab:
            lab = f"pmgr_{b:x}"
            newblocks.append(b)
        body.append(f"&{lab} {{")
        for _, n in sorted(emit[b]):
            body.append(n)
            body.append("")
        if body[-1] == "":
            body.pop()
        body.append("};")
        body.append("")
    pre = []
    if newblocks:
        pre.append("/ {")
        for b in newblocks:
            hi, lo = f"{b >> 32:#x}", f"{b & 0xffffffff:#x}"
            pre += [f"\t/* A PMGR block the base tree has no node for (ADT /arm-io/pmgr). */",
                    f"\tsoc@{b:x} {{",
                    '\t\tcompatible = "simple-bus";',
                    "\t\t#address-cells = <2>;", "\t\t#size-cells = <2>;",
                    f"\t\tranges = <{hi} {lo} {hi} {lo} 0x0 0x4000>;",
                    "\t\tnonposted-mmio;", "",
                    f"\t\tpmgr_{b:x}: power-management@{b:x} {{",
                    '\t\t\tcompatible = "apple,t6050-pmgr", "apple,t8103-pmgr", "syscon", "simple-mfd";',
                    f"\t\t\treg = <{hi} {lo} 0x0 0x4000>;",
                    "\t\t\t#address-cells = <1>;", "\t\t\t#size-cells = <1>;",
                    '\t\t\tstatus = "disabled";', "\t\t};", "\t};", ""]
        pre[-1:] = ["};", ""]
    (args.out / "t6050-pmgr-adt.dtsi").write_text("\n".join(hdr + pre + body))

    keys = ["id", "name", "category", "flags", "block", "offset", "parents", "boot_state",
            "boot_active", "live_genpd", "live_devices", "base_label", "base_status"]
    with open(args.out / "pmgr-review.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    cnt = collections.Counter(r["category"] for r in rows)
    lines = [f"ADT devices: {len(pmgr.devices)}",
             f"pwrstate (not no-ps): {sum(1 for d in pmgr.devices if not d.flags.no_ps)}",
             f"described in the base tree: {sum(1 for r in rows if r['category'].startswith('described'))}",
             f"generated (disabled): {sum(len(v) for v in emit.values())}",
             f"new PMGR blocks: {', '.join(hex(b) for b in newblocks) or 'none'}",
             f"unresolved parent ids: {sorted(unresolved)}", ""]
    lines += [f"{n:4d}  {c}" for c, n in cnt.most_common()]
    (args.out / "pmgr-review-summary.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
