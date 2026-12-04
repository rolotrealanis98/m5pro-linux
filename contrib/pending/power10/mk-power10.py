#!/usr/bin/env python3
"""Pack a power10 TEST payload: the daily's quiet-fast ingredients (fast-boot round 2, "polish") with a power10 kernel.

Copy of m5pro-linux/contrib/pending/fast-boot/mk-fast-boot.py (FASTBOOT_PROFILE=polish), with a DTB choice. Always the test
form: m5.selftest=1 (no network 90 s after network-online -> logs to the ESP, boot.bin.prev restored, reboot) and
watchdog.open_timeout=300, so a boot that fails reverts by itself. Bootargs are the daily f42d76ae's, verbatim.

  KBUILD=kbuild-power10a P10_LABEL=power10-a python3 -I -B mk-power10.py
  KBUILD=kbuild-power10a P10_LABEL=power10-pmgr P10_DTB=t6050-j716s-power10-pmgr.dtb python3 -I -B mk-power10.py

Writes /Volumes/m5pro/bench/pr-verify/<label>-<date>-<sha8>.bin (+ .recipe.txt). Deletes nothing.
"""
import hashlib, importlib.util, os, pathlib, sys
H = pathlib.Path.home()
R = pathlib.Path(os.environ.get("M5", "/Volumes/m5pro")) / "bench/pr-verify"
K = R / os.environ["KBUILD"]
TOOL = H / "Documents/GitHub/m5pro/m5pro-linux-re/tooling/loop-safety/mk-daily.py"
sha = lambda b: hashlib.sha256(b).hexdigest()
LOADER = pathlib.Path("/Volumes/m5pro/out/aura/fastboot-silent-nh/aura.bin")
IR = pathlib.Path(os.environ.get("FASTBOOT_IR", "/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v6.cpio.gz"))   # v6: its self-revert can write the ESP (v5 loops)
# the daily f42d76ae's loader and loader (its recipe); initramfs v6
assert sha(LOADER.read_bytes()) == "331472d72da62ddcc1b0860178399ce04231d02d676950d7020db40dc21804a8"
assert os.environ.get("FASTBOOT_IR") or sha(IR.read_bytes()) == "72d497c4e7fe7d482ab338badec0fb51df35f5e32454c7eeb78f3ef910ca126e", "initramfs is not v6"
img = LOADER.read_bytes()
assert img[-8:] == b"STACKBOT" and len(img) % 0x10000 == 0
sums = {l.split()[1]: l.split()[0] for l in (K/"SHA256SUMS").read_text().splitlines() if l.strip()}
rel = (K/"kernel.release").read_text().strip()
kern, mods = K/"Image.gz", K/f"modules-{rel}.tar.zst"
dtb = K/os.environ.get("P10_DTB", "t6050-j716s-next.dtb")
for f in (kern, dtb, mods):
    assert sha(f.read_bytes()) == sums[f.name], f"{f} does not match SHA256SUMS"
spec = importlib.util.spec_from_file_location("mk_daily", TOOL); mk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mk); mk.M1N1_SIZE = len(img)
mk.BASE = ("console=tty0 quiet loglevel=3 logo.nologo vt.global_cursor_default=0 systemd.show_status=false udev.log_level=3 "
           "plymouth.enable=0 pd_ignore_unused clk_ignore_unused no_console_suspend nvme_apple.flush_interval=0 "
           "m5.root=/dev/nvme0n1p5 kvm-arm.wfi_trap_policy=trap")
mk.NOTCH = b"chosen.asahi,show-notch=1\nchosen.m5pro,gpu=1\nchosen.m5,t6050-display=1\n"
# P10_EXTRA overrides same-named defaults instead of being appended after them: the aurora driver takes the FIRST
# occurrence, so the 2026-11-24 gpu150 file booted with the default 2000 although it carried =150 too.
_defaults = ("log_buf_len=16M rcupdate.rcu_cpu_stall_timeout=21 aurora.m5_pause_timeout_us=2000 "
             "aurora.m5_controller_defaults=1 appledrm.fw27_3_edr=1").split()
_over = os.environ.get("P10_EXTRA", "").split()
_keys = {a.split("=", 1)[0] for a in _over}
extra = " ".join([a for a in _defaults if a.split("=", 1)[0] not in _keys] + _over)
assert len({a.split("=", 1)[0] for a in extra.split()}) == len(extra.split()), f"duplicate key in bootargs: {extra}"
sys.argv = [str(TOOL), "--label", os.environ["P10_LABEL"], "--out", str(R), "--battery", "--m1n1", str(LOADER),
            "--kernel", str(kern), "--dtb", str(dtb), "--initramfs", str(IR), "--extra", extra]
mk.main()
print("release", rel)
