# io10: external I/O prepared for one sitting (offline, 2026-11-24)

Request: `/Volumes/m5pro/bench/requests/io10-1.md` (steps, success lines, failure signs, rollback). Runbook: `bench/requests/io10-runbook.sh`.
Nothing here has been booted.

## What is where

| item | state |
|---|---|
| Kernel `j716s-io10` (`/Volumes/m5pro/wt/io10`) | `j716s-ane2293` (`0c6bb36ed14a`) + the 6 commits of `j716s-extdisp-chain`, cherry-picked with `-x` (noreply author, no gmail). The ATC0 host DTB, tipd renegotiation, USB4 router log lines and the USB-C hotplug fixes were already in the base (checked with `git cherry`: all six commits of `j716s-usb4`/`j716s-atc0-host` are patch-equal to base commits). |
| Loader: aura `j716s-io10` (`/Volumes/m5pro/wt/aura-io10`) | `j716s-camera-1` + external-engine hand-off (`6ad04ef3`, `bfb36556`; the first is what makes dcpext0..3 run on the 27.3 beta, gated by `appledrm.j716s_deep_sleep=1` in the bootargs which aura reads) + upstream #399 (usb-drdN defaults on every ATC port), #302 (hyphenated usb4-N-pcie alias), #435 (USB4 router AP firmware tunable). Built `-DFB_SILENT_MODE -DHOSTWAIT_MS=0`. The s2r commits of the older ext lineage (`s2r-ext-cam2`) are deliberately not in it. |
| Shell: `contrib/omarchy-mac/external-displays` | per-screen scale for non-panel outputs (monitors.lua forces scale 2 on every output), HDMI/DP sound follows the monitor. Omarchy already has hotplug and clamshell scripts. |
| Wi-Fi 352: `wifi-352.md`, `0001-centauri-join-retry-probe-timeout.patch` | analysis of 40 boots of journals; optional module parameters (default = old behaviour); local branch `j716s-io10-wifi352`, not on a shared branch. 6 GHz already joined on 2026-11-22 (ledger row stale). |

## Findings that change the ledger

- `wifi.6ghz`: a 6 GHz EHT 160 MHz join worked on six boots on 2026-11-22 (`wifi-352.md`). Open: throughput, MLO, MBSSID discovery.
- `usb.thunderbolt`: an empty `/sys/bus/thunderbolt/devices` is the idle state (the router stays off until a USB4/TB partner is attached); the live boot logs `router off until a USB4/Thunderbolt partner is attached` for both routers. The loader's router AP firmware tunable (#435) is new in file B/A and is the one real candidate for "domain never forms".
- `usb.host`: tipd already implements `pr_set` (SWSk/SWSr) and `dr_set` (SWUF/SWDF) for the J716s's SN201202x/CD321x ports; `power_role` and `data_role` are writable in sysfs. Never exercised on hardware.
- `display.*`: nothing booted yet; the 27.3 loader hand-off of dcpext0..3 and the firmware-compat fallback are the first things the sitting proves.
- Not in the files (going into next10 with another agent): kernel #2101 (tipd closes the USB4 session before reboot/power off) and #2767 (XDomain discovery across s2idle) matter for docks and sleep.
