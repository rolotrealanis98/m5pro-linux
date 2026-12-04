# Fan control on the J716s (T6050 SMC): findings and safety model (2026-11-24)

Branch `j716s-fan-control` (work volume, from the daily `j716s-ane2293` 0c6bb36ed14a), one commit
`hwmon: macsmc: lease and temperature guard for userspace fan targets; J716s fan control`. Not pushed. Userspace in
`contrib/omarchy-mac/fan-control/`. Nothing here has been written to the SMC yet: all writes are in the attended request.

## What the tree already had (read from the daily)
- `macsmc-hwmon.c` carries the manual-fan machinery (aurora #1084 and later): per-fan `apple,fan-manual-control` property,
  mode key write with an optional unlock key (`Ftst`, absent on T6050), clamp to [min,max], 0 = back to the SMC, restore at
  suspend/shutdown/unbind, KUnit model of the SMC. The J716s DT only lacked the property (J714s got it in #1944).
- So the port of #1944 is two lines of DT. The new work is the safety that #1944 does not have.

## Key evidence (read-only, 2026-11-24, `/sys/kernel/debug/macsmc-hwmon/keys`, saved in the bench folder)
- Present: `F0md`/`F1md` ui8 flags d0 (readable, writable, function), `F0Tg`/`F1Tg` flt d4, `F0Mn`/`F1Mn` flt (min 1350 both),
  `F0Mx` 5349, `F1Mx` 5777, `F0Ac`/`F1Ac`, `FNum`, `F0St`/`F1St`, `fRMN`, `fRMX` (the SMC's own ceiling/floor), `zETM` (120 bytes,
  rw: the High Power mode record of #2056). **No `Ftst`.** 3628 keys.
- Not known yet: the VALUE of `F0md`/`F1md` at rest (0 = auto, 3 = firmware system mode, which refuses manual without an
  unlock key). The old debugfs only prints T*/P* values; the new commit prints `F*` ui8 and `F*`/`fR*` float values (read only), so the
  first step of the test boot is that read. If it says 3, a write is refused with -EOPNOTSUPP and the driver writes nothing.
- J714s (same SMC family, #1944): target accepted without Ftst, fan followed (4000 -> 3996 rpm), 0 returned it to firmware.
  Under firmware control the SMC ceiling `fRMX` is 4950 rpm; only a host target reaches the top third (max 7826 there).
- Idle on the Mac now: fans 0 rpm (off at about 40 C), min 1350, die TCMb 54 C, hottest TVD* 57 C, tainted=4 (not bit 6).

## Safety model
1. Never below the SMC minimum: the driver clamps every target to [F*Mn, F*Mx]; the CLI also refuses below min. 0 is not a speed,
   it is "back to the SMC" (the SMC may then stop the fan, as it does at idle).
2. Back to the SMC automatically: suspend, shutdown, driver unbind (already there; the new watch is cancelled with them);
   a lease: a target lapses `fan_lease_s` (default 120 s, clamped 10-3600) after the last write; the CLI rewrites every 10 s and holds
   for 10 minutes by default, so a dead CLI costs at most 2 minutes at the chosen speed.
3. Refuse and release when hot: DT `apple,fan-guard-keys` (J716s: TCMb, TVD0, TVDA, TVDG, TVDM, TVDP, TVDc). New targets are refused
   with -EAGAIN at or above `fan_guard_c` (default 90 C, clamped 40-100); a watch every 2 s hands manual fans back at that
   temperature. Unreadable or implausible guard readings, or a listed-but-missing key set, count as hot (fail closed).
   The CLI releases earlier (80 C, resumes below 70 C) so the kernel limit is the backstop.
4. "The SMC's loop can always override upward": in manual mode the SMC does NOT run its fan loop for that fan (that is why
   the guard exists); the return is the override. After a hand-back the SMC loop is in charge again and can ramp to `fRMX`.
   Unverified on this Mac: that handing back at a high temperature really makes the SMC ramp (J714s #1944 saw it follow its curve).
5. Kernel thermal policy (GPU governor `macsmc_hwmon_fans_request`) fans are not touched by the lease or watch.
6. Not covered: a hung kernel. The SMC keeps the last manual target if the host dies (no hardware watchdog on the fan keys is
   known); the hardware watchdog reset reboots the SoC, not necessarily the SMC fan state: unknown, to observe once.

## Interaction with power profiles (read-only look at aurora #2056, #2784, #2816, #2846, merged 2026-11-16 to 22)
- High Power mode (`performance` platform profile) writes the `zETM` record (byte 112 = 1.0), which lifts the SMC's own fan
  ceiling under sustained load (J714s: 4950/5350 plateau -> 6100/6600 rpm); it is enabled per board by `apple,high-power-mode`
  on the CLPC node (J616s, J714s). The daily has none of that code and the J716s DT has no property; `zETM` exists here.
  That is the right "performance fan" path (SMC curve, thermal protection active). This tool never writes `zETM`.
- A manual hold is a fixed speed, not a curve: use it for quiet floors and short boosts. For sustained load use High Power
  mode (power agent). A hold while High Power is on is allowed; the guard still returns the fans to the SMC (and its raised ceiling).
- #2448 (merged 11-22) removes the `fan_control` parameter: `fanX_target` is writable only with `apple,fan-manual-control` in
  the DT, which this branch sets. The KUnit suite here no longer uses the parameter.

## Open
- Value of F0md/F1md at rest; whether a manual write works without Ftst on this unit (test step 2).
- SMC behaviour after a hand-back when hot (needs a thermal test, not part of the first request).
- Upstream: #1944 for the J716s is a DT line; the lease/guard commit is a design for discussion (not pushed, no PR).
