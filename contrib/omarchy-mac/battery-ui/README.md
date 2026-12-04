# battery-ui

Two read-mostly tools that settle the `desktop.battery-ui` row: do the power profiles change anything, and does the battery indicator follow the hardware while discharging. Plus the charge-limit decision.

**Findings (2026-11-24, kernel 7.3.0-g0c6bb36ed14a, read-only):**
- `powerprofilesctl` lists performance, balanced, power-saver, all with `CpuDriver: cpufreq` and `PlatformDriver: platform_profile`; the kernel class has `platform-profile-0` (`apple-clpc`). The placeholder driver is gone (the `power-profiles` item, 0.30-9, is installed).
- Profile is `balanced`: caps at the table top (4380000 / 4380000 / 4608000 kHz), governor schedutil. Whether power-saver really lowers the caps on this kernel is what `m5pro-power-check --cycle` answers; the 2026-11-17 measurement said 2652000 / 2652000 / 2880000.
- Charge limit: `m5pro-charge-limit` is the one tool. It is installed, the SMC reports `charge_control_end_threshold` 80 and start 75, saved in `/etc/udev/macsmc-battery.conf` (same file and key omarchy-mac's `omarchy battery charge limit` uses). The upstream script (`omarchy-battery-charge-limit`) is not on this Mac, so there is nothing to choose between: keep ours until the omarchy-mac package is installed, then drop ours (the saved file is shared, no migration).
- Indicator: upower reads `macsmc-battery` (percentage, state, energy-rate, time to empty). The SMC percentage runs about 4 points above energy_now/energy_full (73 % against 68.8 % at the same moment): upower and the bar follow the SMC, which is what macOS shows, so this is not a bug. `power_now` is negative while discharging; upower's `energy-rate` is positive and smoothed.

| | |
|---|---|
| Scope | t6050 (any Mac with an `apple-clpc` platform profile and the SMC battery) |
| Installed | `/usr/local/bin/m5pro-power-check`, `/usr/local/bin/m5pro-battery-watch` |
| Install | `sudo contrib/omarchy-mac/install-item.sh battery-ui` |
| Undo | `sudo contrib/omarchy-mac/install-item.sh --remove battery-ui` |
| Upstream | none: test tools. The charge-limit decision belongs to omacom/omarchy-mac-pkgs (drop `m5pro-charge-limit` once its package is installed) |

Use:
- `m5pro-power-check`: report only.
- `m5pro-power-check --cycle`: switches the three profiles with `powerprofilesctl set` (never sysfs), loads every CPU for 8 s in each, prints the caps, governors and the highest clock seen, then restores the old profile. `--quick` skips the load. Exit 1 if a profile changed nothing.
- `m5pro-battery-watch --minutes 10 --interval 30`: on battery, CSV of upower and sysfs values plus a summary (measured discharge W, upower against sysfs percent). It reads only.
