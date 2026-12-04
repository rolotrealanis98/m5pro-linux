# MagSafe (J716s): LED path and attach/PD state

Branch `magsafe-1` (worktree /Volumes/m5pro/wt/magsafe-1) from j716s-ane2293 (0c6bb36ed14a). Not pushed.

## LED path: the SMC key ACLC, not eic
- J716s SMC key list (3628 keys, debugfs macsmc-hwmon/keys): `ACLC ui8 size 1 flags d4` = readable and writable. Also ACLM/ACID/ACMg/ACPK exist (unknown).
- macOS ADT: `port-magsafe3-1` (port-type 0x11) hangs off the SMC (kernel DT coverage maps it to smc@28c600000); `smc-charger-util` carries `magsafe-auth`. hpm5 (SN201202x, SID 8, features-supported 3 = power in only) has no LED property.
- `eic` `policy-override-led` (the old ledger lead): eic is `exclave-assigned` and has cil-*/mil-* (fpwm, gpio, brightness-floor) properties; it looks like the privacy-indicator (camera/mic) controller. Not MagSafe. Inference from property names, not proven.
- Public evidence for ACLC: AsahiLinux/linux issue 475 ("Add SMC key for charging MagSafe LED", M1 Pro read-only on macOS): in SMC-auto mode ACLC reads 0x03 charged/green, 0x04 charging-not-full/orange, keeps the last value when unplugged. Write values from batt/battery tools, unverified: 0 = SMC control, 1 = off, 3 = green, 4 = orange, 5/6/7 = error once/slow/fast blink. great-andy/AppleSMC README: `-w 1` off, `-w 0` back to system.
- No LED code for it exists in Asahi, aurora or omacom (searched issues/PRs). aurora #2400/#2412/#2440-2442 are DT sharing and sleep gating; omacom linux-aurora #456 (charger-plug wake, opt-in) and #499 (SN201202x PD contract, J514S only, RDO in reg 0x35) are the nearby work.

## Attach/PD state (hpm5)
- The daily's hpm5 node probes in a "sleep state only" mode (log: `sn201202x 1-08: no connector ... sleep state only`): no typec port, no power supply for the MagSafe port (only 1-0a and 2-0c exist in /sys/class/typec). Cause: the J714s sleep-only mode now also covers J716s (apple_t6050_sleep_board).
- Fix: aurora-silicon/linux a36e286698b6 (PR 2039, merged upstream), cherry-picked as e7a1027be56f (author DjDeveloperr kept, `-x` trailer). Expected after boot: `sn201202x 1-08: port controller ready, polled`, a new typec port and `tps6598x-source-psy-1-08` (online=1 with MagSafe attached).
- PD contract (voltage/current): not done; omacom #499 shows the register layout on J514S; unverified on this controller.

## LED driver (macsmc-power)
- Two LED class devices share ACLC: `magsafe:amber:charging` (trigger macsmc-battery-charging) and `magsafe:green:full` (trigger macsmc-ac-online). Amber wins; both off writes 0 (hand back to the SMC), so the LED cannot be left dark with a charger attached. Result: amber while charging, green when attached and not charging (full or held at the 80 % limit; the battery reports "Not charging" there), SMC control when unplugged.
- Nothing is written unless a LED is lit. Triggers are only set by default with `macsmc_power.magsafe_led_auto=1` (default off, until the attended test passes).
- Released (ACLC=0) on driver remove, on shutdown, and when both LEDs go off. Re-asserted on charger events and after resume while ours.
- sysfs: `/sys/devices/platform/soc*/*.smc/macsmc-power/magsafe_led` (read only): `aclc=<live SMC value> written=<last value this driver wrote>`.
- KUnit: suite macsmc-power-magsafe-led (6 cases).
- Unverified: that the SMC does not overwrite ACLC; the 0 value really returning control; discharging-while-attached shows green here (macOS unknown).
