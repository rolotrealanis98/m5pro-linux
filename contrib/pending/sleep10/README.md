# sleep10: DCP display power-down and deep sleep on today's daily (2026-11-24)

Status: built, not run. Attended request: `/Volumes/m5pro/bench/requests/sleep10-1.md` (bench, not in the repo).

## Kernel

`j716s-sleep10` (local, not pushed) = `j716s-ane2293` (`0c6bb36ed14a`, the daily) + 59 commits (tip `1a416e9b5dd1`):

- 44: `j716s-next8..j716s-next8-sleep1` (27.3 DCP sleep v1/v2, Jens Axboe's K116s deep-sleep fixes, J716s flags and DT, #2121,
  RTC-alarm rule, tas2764 check off). Tree identical to `j716s-t2-sleep` after them.
- 13 upstream picks: #2177 (T6050 power word through its region: the J716c's reset in every deep sleep), #2120 (wake source
  names), #2445 x5 (dark wake on a port event with the lid closed, SMC-alone wake, macsmc waits at `.prepare`, RTKit saved-lane
  echo), #2602 (V27 settle takes late messages), #2599 + #2677 (AP IDLE slow-ack logging), #2606 (AOP2 before AOP), #1968 (power
  words lost across a wake), #2962 (display DART dark during DPMS, hw.s2r path; inert here).
- 2 ours: the J716s DPMS level 2/3 marks disp0's DART dark while the display's power words are off (the #2962 reset, on
  our firmware-27 path); the daily's 27.3 EDR ramp (`appledrm.fw27_3_edr`) is dropped when DPMS level 1-3 or the deep sleep turns the display
  off (`_dcp_poweroff()` does it for every other power-off; the sleep paths bypass it).

Port conflicts: `dcp-internal.h` (adjacent externs, both kept), `dcp-peer-probe-v27.inc` vs the daily's `dcp_dev_groups[]`
(panel-calibration group moved there), `sleep-t6050.h` (#2120 against J716c-series fields we lack), `dcp-v27-sleep.inc` (#2602's
log line beside our J716s one).

Not taken, with reasons (incl. #2488/#2557/#2729/#2664 s2idle links, `j716c/dcpext-27-2`): in the request ("Not taken"). Watch: open #2465 removes `appledrm.v27_sleep_power_oob`.

## Staging

1. Display power-down alone: the daily's silent loader (no S2R mailbox, so no deep sleep possible), runtime
   `appledrm.j716s_sleep` 1, then 3 (secure port guess at `0x4cae7c000`; the J716s ADT has no `dcp-exclave-mailbox`).
2. Deep sleep: silent build of aura `j716s-s2r-ext-cam2`, flags `appledrm.j716s_deep_sleep=1 appledrm.j716s_panel_av=1
   apple_sleep.t6050_boot_writes=1 apple_sleep.t6050_alarm_optional=0`, `mem_sleep_default=s2idle`. RTC alarm as the guaranteed
   wake (read by the sleep driver over SPMI; the PMU RTC's Linux interrupt is only in `j716s-next9`).

## Battery power without cables

Awake: `power_now` and the SMC's Total System Power every 2 s. Asleep: `charge_counter` (µAh) x mean `voltage_now` before and
after, two sleeps of different length, slope between them (removes the entry/exit cost). Helpers: `/Volumes/m5pro/bench/sleep10/mac/s10-lib.sh`.

## Drafts (not installed)

- `files/etc/systemd/logind.conf.d/50-m5pro.conf`: lid close suspends (replaces lock-only) once a lid and power-key wake from
  s2idle is proven on the daily. Install and undo in the request, section L.
- `files/etc/tmpfiles.d/m5pro-dcp-dpms.conf`: `appledrm.j716s_sleep=1` at boot, after stage 1 passes.

## Dependencies

- N1: a deep sleep powers it down; `centauri_t6050_rewake_worker()` re-enumerates it at the wake. Never run on a J716s. The
  firmware-halt recovery work (`j716s-n1-recover`) is in the same driver; sleep10 does not touch centauri.
- RTC wake for s2idle: `j716s-next9` / `j716s-rtc-wake` (SPMI gen-4 interrupts). Check its SPMI interrupts against the sleep
  driver's own SPMI transfers when the branches meet.
