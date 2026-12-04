# boot.ab: userspace-dead partial hang recovery, and the stage-1 0017 ceremony (document only) (dist10)

## The gap
`systemd` owns the Apple SoC watchdog (`RuntimeWatchdogSec=60`, `RebootWatchdogSec=5min`, installed by loop-safety v2) and feeds it from PID 1's event loop. A hang
that blocks the filesystem, the NVMe queue or every userspace process but leaves PID 1 running is therefore never reset. A hang that stops PID 1 (or the whole kernel) already is:
bite at ~60 s, stage 1 falls back to `boot.bin.prev`.

## m5pro-liveness (built, 7 tests, `python3 -I -B tests/test_liveness.py`; `once` run on the Mac read-only with the probes that do not write)
A `Type=notify` daemon (stdlib Python) that feeds **its own** systemd watchdog only while probes that need the parts that wedge all answer:
`io` (write + fsync 4 KiB on the root, 30 s), `systemd` (`systemctl is-system-running` answers in 20 s), `dstate` (>= 3 tasks continuously in uninterruptible sleep for 120 s),
`compositor` (Hyprland's socket answers; **off** by default, owner decision). A probe that blocks leaves its worker thread behind and counts as failed (the daemon itself never blocks).
After `FAIL_SECONDS` (120) of a failing probe, outside the 300 s boot grace and without `/run/m5pro-liveness.pause`: sysrq `w` and `l` (blocked-task and all-CPU backtraces into the
kernel log, which journald, `m5-crashlog ship` and netconsole carry away), `liveness-last.json`, PMU `boot_stage` 0x35, then `ACTION`:
`panic` (sysrq `c`: PANIC_TIMEOUT=10 restarts, **iBoot counts it as a failed boot**, so stage 1 boots `boot.bin.prev` once; seen 2026-11-07, CRASHLOG-PRAM) or `reboot` (sysrq `b`: not counted).
Reset-loop guard: never twice within 900 s. Backstop: `WatchdogSec=240` + `FailureAction=reboot-force` if the decision itself cannot run.
**Ships as a dry run (`ACTION=log`)**: it logs what it would do and keeps petting, so even the backstop cannot fire. Arming is an owner decision (`ACTION=panic` in `/etc/m5pro/liveness.conf`).
Evidence on the Mac (read-only, 2026-11-24): `kernel.sysrq=16` (so the daemon sets the mask to 8 only at the moment of acting), `kernel.panic=10`, `kernel.hung_task_panic=0`,
`RuntimeWatchdogUSec=1min`; probes: `systemd running 0.00 s`, `dstate 0`, `compositor ok 0.00 s` on the live Hyprland. The attended test is in `dist10-1.md`.
Limits: the daemon is userspace, so a hang that stops all scheduling is covered by the hardware watchdog, not by it; a legitimately long fsync (> 30 s) during a heavy write burst
would count (the 120 s FAIL_SECONDS absorbs it); `io` writes 4 KiB per cycle (10 s): negligible wear but nonzero.

## Stage-1 0017 install: owner ceremony, documentation only (nothing here installs it)
What it is: m1n1 stage-1 patch `contrib/pending/boot-ab/firstboot/0017-chainload-check-the-image-against-its-directory-entr.patch` (+ `mk-stage1-0017-vars.diff` for the
variables builder): checks the image size against the FAT directory entry (a truncated payload no longer boots as a counted failure), re-arms the watchdog after the read,
reports the decision in `chosen/m5pro,stage1`, and with `chainload.stage-mark=1` writes PMU boot_stage 0x31/0x32 so that a counted *restart* (error stage 0x00, the SSD-busy race of
`firstboot/REPORT.md`) boots the **primary** instead of falling back. Compile-checked only; never run on hardware.
Why it is a ceremony: stage 1 is the stub's raw boot object; replacing it needs macOS's `kmutil configure-boot` from the paired 1TR, and a stage 1 that boot-loops can leave the Mac on the USB proxy.
Sequence (existing tools, `host/macos/`): (1) build the stage-1 with `mk-stage1` carrying `chainload.fallback=m1n1/boot.bin.prev chainload.wdt=150 chainload.stage-mark=1`, keep the currently
installed stage-1 as `known-good.bin`; (2) in macOS `sudo host/macos/stage1-install.sh <image>` (copies every image to `/Volumes/Omarchy/m1n1/` on the stub for 1TR use); (3) shut down,
power-hold -> Omarchy -> Options -> Utilities -> Terminal, `kmutil configure-boot -c /Volumes/Omarchy/m1n1/<image> --raw --entry-point 2048 --lowest-virtual-address 0 -v /Volumes/Omarchy` (or
`1tr-stage1.sh` served from the Studio), reboot; (4) verify: `cat /proc/device-tree/chosen/m5pro,stage1` shows the decision, a clean reboot is `primary`, then the negative tests (a counted
restart boots primary; a hung payload falls back); (5) rollback is the same `kmutil` line with `known-good.bin`. Owner present, AC power, a backup of the ESP payloads first, 45 minutes.
The liveness daemon works without 0017; with 0017 the 0x35 mark and the counted-restart policy become distinguishable in `m5pro,stage1`.

## Files
`m5pro-liveness`, `files/etc/systemd/system/m5pro-liveness.service`, `files/etc/m5pro-liveness.conf.example`, `install.sh [--dry-run] [--remove]` (keeps an existing conf), `tests/test_liveness.py`.
