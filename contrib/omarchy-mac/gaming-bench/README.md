# gaming-bench: native game benchmarks on the J716s

- Scope: `J716s` (any Linux Apple Silicon with a live Hyprland session and `macsmc_hwmon`). Status: harness installed on the Mac; first results 2026-11-25
  (partial: the Mac was rebooted into another kernel by another agent mid-run).
- `m5pro-gamebench NAME SECONDS -- CMD...` (root): runs CMD as the desktop user, logs `WAYLAND_DEBUG=client`, takes frame cadence from the busiest
  `wl_surface.commit` stream (a commit pair under 0.5 ms counts as one frame), samples once a second the hottest die channel (every hwmon `temp*` that has a
  `_crit`), fan rpm, system and heatpipe power, and the GPU firmware power and budget (`/sys/kernel/debug/aurora-g17/firmware_reports`, read directly, never
  recursively). Refuses to run unless `uname -r` is 7.3.0-gccd8d4ac1ab1 (`GB_KERNEL` overrides). `m5pro-gamebench-sum` prints the summary line.
- `tso-probe.c`: `prctl(PR_SET_MEM_MODEL, TSO)` probe (constants 0x4d4d444c / 0x6d4d444c from the Asahi series, not in the stock headers).
- Installed: packages `supertuxkart 1.5-2`, `vkquake 1.37.0-2`, `ironwail 0.8.2-3`, `lhasa` (to unpack the Quake shareware installer); Quake shareware data in
  `/var/tmp/qsw/id1/pak0.pak` (id Software shareware 1.06 from ftp.gwdg.de, owned by rolo); scripts in `/usr/local/bin`; output in `/var/tmp/gamebench/`.
- Install: `install -m755 m5pro-gamebench m5pro-gamebench-sum /usr/local/bin/`. Undo: `pacman -R supertuxkart vkquake ironwail lhasa; rm /usr/local/bin/m5pro-gamebench*; rm -r /var/tmp/qsw /var/tmp/gamebench`.
- Not in the Arch ARM repos: Xonotic, 0 A.D., OpenMW (they would need AUR builds). In them: supertuxkart, vkquake, ironwail, luanti, openttd, supertux.
- Upstream target: none (personal tooling); the frame-cadence method could go to aurora-diag.

## Results, 2026-11-25, AC, `performance` profile, kernel 7.3.0-gccd8d4ac1ab1 (panel 3456x2234 @ 120 Hz VRR, scale 2)
| Game / run | avg fps | 1 % low | p99 frame ms | die max C | fan max rpm | system W | GPU W avg/max | GPU budget W |
|---|---|---|---|---|---|---|---|---|
| vkcube (windowed) | 120.0 | 118.9 | 8.41 (jitter 0.03 ms) | 57 | 0 | 33.9 | 3.8 / 4.2 | 98.9 |
| vkQuake 1.37 Vulkan, demo1 loop, 1920x1080 windowed, vsync off | 61.3 | 60.0 | 16.68 | 64 | 1899 | 49.4 | 5.9 / 13.6 | 98.9 |
| vkQuake, native 3456x2234 fullscreen, vsync off | 83.9 | 71.7 | 13.95 | 70 | 3327 | 63.2 | 12.0 / 15.1 | 98.9 |
| SuperTuxKart 1.5 (GLES 3.2 on Mesa 26.3.0-devel), 1 lap lighthouse, 1920x1080 windowed | 119.9 (vsync cap) | 115.0 | 8.69 (max 23.5) | 68 | 3062 | 58.0 | 9.8 / 12.8 | 98.9 |
Notes: these are light loads; the GPU never left a few percent of its 98.9 W budget and the die stayed under 70 C. The windowed 1080p vkQuake runs at the
compositor's 60 Hz pace while the fullscreen run is not paced by it. Frame pacing on the 120 Hz panel is clean: vkcube 8.33 ms median with 0.03 ms jitter;
STK 8.33 ms median, 99th percentile 8.69 ms. Not measured: ironwail (GL), STK uncapped / Vulkan renderer, native-resolution STK, sustained heat runs.
