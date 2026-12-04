# next10 notes (2026-11-24)

Combined daily-candidate kernel for the J716s: one attended boot validates the small items that are measured or nearly ready.
Request: `/Volumes/m5pro/bench/requests/next10-1.md`. Notes and logs: `/Volumes/m5pro/bench/next10/`. Nothing pushed, nothing booted.

Kernel: branch `j716s-next10` (worktree `/Volumes/m5pro/wt/next10`, 45 commits over `j716s-ane2293` 0c6bb36ed14a, the daily) and the
fallback `j716s-next10-safe` (worktree `/Volumes/m5pro/wt/next10-safe`, 32 commits: no RTC/SPMI interrupt, no SD reader, no thermal zones).
Packer: `mk-next10.py` (the fast-boot daily recipe with the next10 kernel and a chosen DTB). Build: `/Volumes/m5pro/bench/next10/build/build-next.sh`
(tooling `build-next.sh` plus the three extra DTBs).

## Per item

1. **gpu.pm**: the two gpu-pm commits (J716s power words behind `aurora.m5_j716s_observed`, residency table in debugfs) are NOT in the daily
   (the param does not exist there), so they are in the kernel; the boot parameter `aurora.m5_j716s_observed=1` is on the test cmdline.
   Earlier A/B (one run each, battery 80 % not charging): idle 3.9 vs 4.1 W, glmark terrain 653 vs 602 (+8.5 %), compute.heavy equal.
   The request holds the 3x-per-arm repeat; the control arm is the same kernel and DTB without the param (a second file).
2. **soc.edac**: `3207240ac7de` only (EDAC T6050 error and event-log handlers + the two DT nodes). The AES commit on the same branch is left out.
3. **cpu.cpufreq**: no kernel change. The ledger sentence "power-saver does not yet lower scaling_max_freq" is stale: `contrib/omarchy-mac/power-profiles/`
   records power-saver capping every policy at 60 % (2652/2652/2880 MHz) on 2026-11-17 with `omarchy-power-profiles-daemon` 0.30-9 (edge) and the
   no-boost fix (daily commit `11b0bc3d224d`). The live Mac still has 0.30-9, no `cpufreq/boost` file, `scaling_driver` `apple-cpufreq`, and
   every cpufreq commit in the daily predates that verification (last 2026-11-16). 0.30-9 caps through the `apple-cpufreq` driver name. What was
   never repeated is the cap on the current daily, so the request does one `powerprofilesctl set power-saver` check with diagnostics
   (`journalctl -u power-profiles-daemon`, cap per policy, `platform-profile`), then sets balanced again.
4. **power.thermal**: the stage A/B DT from `contrib/pending/platform/patches/omarchy-m5/0001/0002` was written for pinned hwmon channels; the daily now
   discovers every readable float T* key (`apple,discover-temperatures`, 269 channels, key order), so zones refer to the discovered index
   (hwmon tempN minus one; read from the live Mac). Stage A: 11 monitoring zones, no trips, polling 0. Stage B: passive 95 C (hysteresis 3)
   and hot 105 C on the four CPU zones (cpufreq cooling of cpu0/6/12), battery hot 50 C notify only, no critical trip. Governor: `step_wise` made
   the default in `j716s.config` (asahi.config defaults to `power_allocator`, which needs OPP power data T6050 lacks). The risk: the index mapping
   is only valid for this SMC's key set (check Z1 in the request compares each zone with its hwmon label first).
5. **sleep.rtc-wake and the next9 grabs**: all of next9's commits except `2d79d111` (Wi-Fi crash-log/AWDL-frame debugging, the AirDrop work)
   plus `#2616` (macsmc RTC `set_time` return value + macsmc-reboot nvmem return value) and `be7754062eb9` (Thunderbolt s2idle control-hold clear,
   applied clean on the daily; it is the satchlj branch, open upstream). `rtc0` on this Mac is `apple-pmu-rtc` (hctosys, systohc); the macsmc RTC is `rtc1`,
   so #2616 does not touch the clock that NTP writes; it fixes `set_time` of rtc1 only. The F6 -> Do Not Disturb commit in the daily is `06c5e3744244`; next9 reverts it
   (`a0c2f7ef91be`) and takes upstream's moon-key mapping (`8282dc000efa`). The list is in `/Volumes/m5pro/bench/next10/next10-commits.txt`.
6. **storage.sdxc**: `54b661e540b8` and `75559f8e8dab` from `j716s-sdxc`, then a commit that makes port 1 `status = "disabled"` unless the DTB defines
   `T6050_J716S_SDXC` (`t6050-j716s-sdxc.dts`, pattern of `t6050-j716s-atc0-host.dts`). The default DTB is the daily's plus a disabled node.
7. **video.jpeg**: `video/jpeg-roundtrip/` (`ajpeg-roundtrip.c`, `run.sh`). The engine is an ENCODER (NV12/NV16 -> JPEG; `apple-jpeg`, `/dev/video10`, `/dev/video11` on the daily): the round trip is encode on the
   engine, decode with `djpeg -grayscale` and a luma PSNR gate (30 dB).
8. **smc.poweroff**: a last step in the request; `macsmc-reboot` "Handling reboot and poweroff requests via SMC" is already in dmesg on the daily.
9. **N1 recovery slot**: `j716s-n1-recover` @ `a413e9287d30` (build succeeded, release 7.3.0-ga413e9287d30, request `n1-recover-1.md`) is carried in `j716s-next10` as the cherry-picks
   `b28e65ca68b0` (PCI) and `7e0ed1009f38` (centauri, patch-id identical to `a413e9287d30`); they are NOT in `j716s-next10-safe`. A branch merge conflicts in `pcie-apple.c`
   and needs a 50 min rebuild, so it is not done; if the branch moves on, `git -C /Volumes/m5pro/wt/next10 cherry-pick -x <new commits>` and rebuild. No centauri file was edited by this work.
10. **sensors.motion**: `ec2b5c499ecf` (AOP accelerometer and gyroscope DT) plus aura `j716s-next10` `bba0d136` (T6050 motion calibration); combined files only.

Result (2026-11-24 10:40): kernels built (`7.3.0-gec2b5c499ecf`, 45 commits; safe `7.3.0-gb20771aae875-dirty`, 32), loader `/Volumes/m5pro/out/aura/next10-silent-nh/aura.bin`,
four payloads packed (test, safe, control, thermalb); see the request.
