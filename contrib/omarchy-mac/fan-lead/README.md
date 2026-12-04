# fan-lead (m5pro-fan-lead) on the J716s

Runs the fans ahead of the SoC heat under sustained load, on AC in the `performance` profile only (macOS's High Power
mode is the model: full cooling on AC when asked for, the SMC's quiet curve otherwise). Background and numbers:
`/Volumes/m5pro/bench/requests/gpu-power-2b.md` (lever 2).

- Scope: `J716s` (any T6050 laptop whose DT gives the SMC fans a lease and guard). Status: **measured on a test kernel
  (gpu-power-2b), not installed**; the hottest-die input (CPU-only loads) is unit-tested only. Needs the `j716s-fan-control` kernel commits (hwmon `fan*_target` writable, 120 s lease,
  90 C guard); on a kernel without them the unit does not start (`ConditionPathExists` on `fan_lease_s`).
- Why: on Linux the SMC keeps both fans at their minimum (1350/1458 rpm) under sustained load: 10 min of glmark2 terrain
  reached a 106 C hotspot, terrain + 12 CPU threads 100 C in 41 s. With this daemon (first version, 20 s projection): 72.9 C
  and 81.7 C (5 min, full CPU clocks), same terrain score (652 vs 648), 2.3 W less system power. The smoothed version here
  (EMA, 10 s projection) is untested on hardware.
- For the daily, the kernel path comes first: `aurora.m5_thermal_governor=5` with `j716s-gpu-thermal` 26161ee28320 (the GPU
  governor's own fan curve and power budget; 87-90 C, GPU-busy loads only, no userspace). This daemon adds CPU-only loads
  and a cooler, louder curve.
- Guard (fixed 2026-11-25 on `wip/j716s-daily-on-main-thermal-20261124`, request `main-rebase-2.md`): at 90 C the kernel
  now runs every fan at its maximum and holds it until the hottest guard channel is below 80 C (DT hysteresis, hwmon
  `tempN_crit_hyst`), then hands back. The old fan-control kernel (`j716s-fan-control` 7811a9626ed9) handed the fans to
  the SMC at 90 C, which on Linux means the minimum: do not run this daemon on that kernel.
- Upstream target: the kernel lease/guard goes with the J716s fan-control work (aurora-silicon/linux macsmc-hwmon, a design
  for discussion, not posted); this daemon belongs in omarchy-mac (omacom) next to `m5pro-fan`, or is replaced there once
  the J716s's High Power record (`zETM`) is known and the performance profile can ask the SMC itself.

## What it does
- Every 2 s: reads the hottest SoC/CPU die channel (the kernel's guard channels, the hwmon `temp*_input` with a `temp*_crit`:
  TCMb, the CPU cluster maximum and the TVD* die sensors; TCMb alone on a kernel without them), so a CPU-only load ramps the
  fans as well as a GPU one. It smooths that, predicts it 10 s ahead from its rise over the last 10 s, and sets both fans from
  their minimum at 62 C to their maximum at 86 C (predicted). On taking over it never goes below the speed the SMC (or the
  guard) is running. Below 58 C for 30 s it hands the fans back (`0`).
- Rewrites every 10 s; the kernel drops a target 120 s after the last write (a dead daemon costs two minutes at most).
- At the guard (90 C, device tree, `tempN_crit`) the kernel runs both fans at their maximum and refuses targets (EAGAIN,
  logged once) until below `tempN_crit_hyst` (80 C); the daemon then takes over again from that speed.
- Off in `balanced`/`power-saver` or on battery: the SMC drives the fans (quiet, efficient).

## Install / undo
```
sudo bash install.sh              # /usr/local/sbin/m5pro-fan-lead + m5pro-fan-lead.service (enabled)
sudo bash install.sh --uninstall  # stops it (fans back to the SMC) and removes both files
m5pro-fan-lead status             # read-only: active or not and why, TCMb, what it would set
```
Test without a Mac: `python3 -I -B tests/test_fan_lead.py` (fake hwmon: CPU-only load, hottest channel, unreadable
channels, TCMb fallback, refused targets during a guard hold, release), or by hand
`M5PRO_FAN_HWMON=<fake hwmon dir> M5PRO_FAN_LEAD_FORCE=1 m5pro-fan-lead run --once`.
