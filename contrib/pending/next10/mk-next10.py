#!/usr/bin/env python3
"""Pack a next10 payload: the quiet-fast daily's loader, initramfs v6 and bootargs with the next10 kernel and a chosen DTB.

Derived from contrib/pending/fast-boot/mk-fast-boot.py (same recipe as daily-20261123-f42d76ae). A TEST payload by default
(m5.selftest=1, watchdog.open_timeout=300: reverts by itself); NEXT10_DAILY=1 builds the no-selftest form.

  KBUILD=kbuild-next10      NEXT10_LABEL=next10-1     NEXT10_EXTRA=" aurora.m5_j716s_observed=1" python3 -I -B mk-next10.py
  NEXT10_DTB=t6050-j716s-next10-b.dtb   (stage B thermal) | t6050-j716s-next.dtb (plain j716s DTB, the fallback kernel)
Writes /Volumes/m5pro/bench/pr-verify/<label>-<date>-<sha8>.bin (+ .recipe.txt). Deletes nothing.
"""
import hashlib, importlib.util, os, pathlib, sys
H = pathlib.Path.home()
R = pathlib.Path(os.environ.get("M5", "/Volumes/m5pro")) / "bench/pr-verify"
K = R / os.environ.get("KBUILD", "kbuild-next10")
TOOL = H / "Documents/GitHub/m5pro/m5pro-linux-re/tooling/loop-safety/mk-daily.py"
sha = lambda b: hashlib.sha256(b).hexdigest()
# FASTBOOT_PROFILE=polish (round 2): the silent aura without the USB proxy window (fastboot-silent-nh), initramfs v6 (init output
# fully silent under `quiet`, self-revert unit Type=exec) and the polished bootargs. Default profile "quiet" is round 1.
POLISH = True   # the quiet-fast daily payload (loader fastboot-silent-nh, initramfs v6, polished bootargs)
LOADER = pathlib.Path(os.environ.get("NEXT10_M1N1", "/Volumes/m5pro/out/aura/fastboot-silent-nh/aura.bin" if POLISH
                                     else "/Volumes/m5pro/out/aura/aura-j716s-camera1-nohostwait.bin"))
IR = pathlib.Path(os.environ.get("NEXT10_IR", os.environ.get("FASTBOOT_IR", "/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v6.cpio.gz") if POLISH
                                 else "/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v4q.cpio.gz"))
img = LOADER.read_bytes()
assert img[-8:] == b"STACKBOT" and len(img) % 0x10000 == 0, f"{LOADER} is not a plain stage 2 image"
sums = {l.split()[1]: l.split()[0] for l in (K/"SHA256SUMS").read_text().splitlines() if l.strip()}
rel = (K/"kernel.release").read_text().strip()
DTBNAME = os.environ.get("NEXT10_DTB", "t6050-j716s-next10.dtb")   # next10 (SD + stage A), next10-b (stage B), next (plain j716s)
kern, dtb, mods = K/"Image.gz", K/DTBNAME, K/f"modules-{rel}.tar.zst"
for f in (kern, dtb, mods):
    assert sha(f.read_bytes()) == sums[f.name], f"{f} does not match SHA256SUMS"
spec = importlib.util.spec_from_file_location("mk_daily", TOOL); mk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mk); mk.M1N1_SIZE = len(img)
if POLISH and not os.environ.get("NEXT10_VERBOSE"):
    # round 2: no kernel logo (CONFIG_LOGO=y draws the Omarchy logo at the fbcon take-over), no systemd status, quiet udev, no
    # Plymouth (it only ran in text mode here and took the VT/DRM for nothing). console=tty0 stays: errors and the initramfs
    # failure DIAG still reach the panel. tty1 stays blank because the userspace install no longer starts a getty there.
    mk.BASE = ("console=tty0 quiet loglevel=3 logo.nologo vt.global_cursor_default=0 systemd.show_status=false udev.log_level=3 "
               "plymouth.enable=0 pd_ignore_unused clk_ignore_unused no_console_suspend nvme_apple.flush_interval=0 "
               "m5.root=/dev/nvme0n1p5 kvm-arm.wfi_trap_policy=trap")
elif not os.environ.get("NEXT10_VERBOSE"):
    # was: earlycon=efifb keep_bootcon console=tty0 loglevel=8 pd_ignore_unused clk_ignore_unused no_console_suspend ...
    mk.BASE = ("console=tty0 quiet loglevel=3 vt.global_cursor_default=0 pd_ignore_unused clk_ignore_unused "
               "no_console_suspend nvme_apple.flush_interval=0 m5.root=/dev/nvme0n1p5 kvm-arm.wfi_trap_policy=trap")
mk.NOTCH = b"chosen.asahi,show-notch=1\nchosen.m5pro,gpu=1\nchosen.m5,t6050-display=1\n"
# the daily's extras, verbatim from its recipe
extra = ("log_buf_len=16M rcupdate.rcu_cpu_stall_timeout=21 aurora.m5_pause_timeout_us=2000 "
         "aurora.m5_controller_defaults=1 appledrm.fw27_3_edr=1") + os.environ.get("NEXT10_EXTRA", "")
common = ["--out", str(R), "--battery", "--m1n1", str(LOADER), "--kernel", str(kern), "--dtb", str(dtb),
          "--initramfs", str(IR), "--extra", extra]
if os.environ.get("NEXT10_DAILY"):
    sys.argv = [str(TOOL), "--daily", "--force"] + common            # promoted form: no m5.selftest, no self-revert
else:
    sys.argv = [str(TOOL), "--label", os.environ.get("NEXT10_LABEL", "next10")] + common
mk.main()
print("release", rel)
