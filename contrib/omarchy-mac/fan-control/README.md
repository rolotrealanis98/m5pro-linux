# Fan control (m5pro-fan) on the J716s

Status: **built, not installed; no fan write has been done on the Mac yet** (attended request
`/Volumes/m5pro/bench/requests/fan-control-1.md`). Needs the `j716s-fan-control` kernel branch to set speeds; reading
(`m5pro-fan status`) works on the daily. Design and evidence: `contrib/pending/fan-control/NOTES.md`.

## What it does
- `m5pro-fan status [--json]`: both fans (rpm, min, max, target), the hottest guard temperature, whether a hold runs.
- `m5pro-fan set RPM|N% [--fan 1|2|all] [--hold SECONDS]`: hold a speed in the background (systemd `--user` unit
  `m5pro-fan-hold`), 10 minutes by default, 0 = until `auto`. Below the fan's minimum is refused.
- `m5pro-fan auto`: stop and give the fans back to the SMC. `m5pro-fan toggle`: boost on/off (speed in
  `~/.config/m5pro-fan/boost`, default 50% of the fan's min..max). `m5pro-fan is-on`: exit 0 while a hold runs.
- Omarchy menu row **Fan boost** (System, check mark while on).

## Safety (kernel enforced, so a crashed tool cannot leave a fan fixed)
Target lapses 120 s after the last write; at the DT's `apple,fan-guard-millicelsius` (J716s: 90 C; the SMC reports none, the driver has none built in, without it manual control is off) every fan runs at its maximum and new targets are refused
until the hottest guard sensor is `apple,fan-guard-hysteresis-millicelsius` below it (J716s: 80 C, hwmon `tempN_crit_hyst`), then the fans return to the SMC (kernel `wip/j716s-daily-on-main-thermal-20261124`; the older `j716s-fan-control` kernel handed them back at 90 C); suspend, shutdown and driver unbind return them; this tool rewrites every 10 s, releases 10 C below that limit (read from hwmon `tempN_crit`) and resumes 20 C below it.
The 90 C guard and the 80 C release were approved by the owner on 2026-11-25.
Tunables (root): `/sys/module/macsmc_hwmon/parameters/fan_lease_s` (10-3600) and `fan_guard_c` (can only lower the DT limit).

## Install / undo
```
sudo bash install.sh rolo             # m5fan group, udev rule (group may write fan*_target), ~/.local/bin/m5pro-fan, menu row
sudo bash install.sh --uninstall rolo # hands the fans back, removes the files and the menu row (group stays)
```
Log out and in once (group). Test without a kernel: `M5PRO_FAN_HWMON=<fake hwmon dir> m5pro-fan _hold 3000 --hold 6`.
