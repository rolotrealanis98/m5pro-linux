# Wi-Fi: the first-association failure (firmware status 352) and 6 GHz, offline (2026-11-24)

Read-only: the MacBook's journals of 40 boots (2026-11-17 to 11-24), `drivers/net/wireless/apple/centauri/t6050/centauri_wifi.c`.

## What 352 is

- `JOIN_BAD_RF_PROBE` (the firmware's `BadRfConditionsProbe`, `centauri_wifi.c`): the join gave up at the **probe step** because no probe response came.
  Its siblings: 305 probe timeout, 306/308 auth/assoc timeout, 353/355 bad RF at auth/assoc; 100+N is the AP's status N (130 = AP status 30,
  "association rejected temporarily"); 1 = deauth reason 1.
- The connect command carries TLV 63763 = five le32 `{260, 6000, 2000, 15000, 300}` (macOS's values, meaning not documented in our notes).
  The failures arrive **about 550 ms after the command** (08:50:33.762 command, 08:50:34.314 failure; 05:02:39 -> 05:02:40), i.e. two waits of the first
  value (260 ms) plus overhead. A join that works takes about 850 ms. Reading: the first timeout is a probe wait, tried twice.

## The data (journals, `wpa_supplicant` + `centauri` lines)

- Not tied to the boot or to wake: 13 of the 20 boots from 11-23 06:47 to 11-24 at home had a failed first join (statuses 352 on 5 GHz mostly); the same BSS (`...:1d:1d`, 5 GHz ch 36, `...:1d:1c`, 2.4 GHz ch 6)
  joined first time on boots -19, -17, -16, -14, -4 (and 2.4 GHz first on -9, -5) (same flow: MAC reset by NetworkManager 120 ms before, `host power state awake`, TX defaults, connect).
- Not 5 GHz only: the 2.4 GHz BSS failed with 1, 306, 308, 130 and 352 on other boots. Not the AP only: on 11-18 (hotel network) the 5 GHz BSSes
  `<hotel BSS 1>`, `...:ca:c0`, `<hotel BSS 2>`, `...:d4:e0` failed 352 too (mid-session roams).
- It always goes away: the supplicant's next try 1-10 s later (other band, or the same BSS) succeeds, and a later 5 GHz roam works (boots -18, -13).
  The same payload works later in the same boot, so the content of the connect command is not the cause.
- Signal here is weak: `-64 dBm` on 2.4 GHz at the desk today.
- A 6 GHz BSS never failed this way (see below).

## Reading and the patch

The first 260 ms probe wait is the only host-controlled number on this path, and the failure is "no answer in two tries". Both a longer first wait and
a repeat of the join are cheap, self-contained experiments, so `0001-centauri-join-retry-probe-timeout.patch` adds two module parameters,
**default = old behaviour**: `join_probe_ms` (260) and `join_retries` (0, at most 3; repeats the same connect command on status 305/352 only).
The patch is on the local branch `j716s-io10-wifi352` (one commit on `j716s-io10`, not shared). Nothing proves the firmware honours a longer first value;
the test (`io10-1.md`, Wi-Fi part) measures it: 800 ms and 2 retries, then compare the first-join success rate over 10 reboots/rejoins against the control.
If neither helps, the cause is firmware/RF (the `-64 dBm` weak link, or the AP ignoring probes from a client it still has an association for) and the
fix belongs with the firmware's join policy, not here.

Candidates the data does not exclude: (a) AP-side state for our MAC after a hard reset (no deauth sent), which fits status 130 but not 352;
(b) a cold PHY calibration on the first channel change after "host power state awake" (fits "first join", not the successes); (c) a weak signal at
the join instant. A 10-boot A/B with the parameters separates (b) from (a)/(c).

## 6 GHz: it already worked once, the ledger row is stale

- 2026-11-22, boots -25 to -20 (six in a row): `Trying to associate with <home 6 GHz BSS> (SSID='<home SSID>' freq=6135 MHz)` -> `CTRL-EVENT-CONNECTED`
  in 1 s; the driver logged `Wi-Fi link: 802.11be (EHT), 6 GHz channel 47, 160 MHz` (6135 MHz = channel 37, the 160 MHz block's centre is 47) on a
  Wi-Fi 7 router elsewhere. Passive scanning found the BSS, SAE + PMF join worked, no 352 on any of these boots.
- So `wifi.6ghz` should read "joined a 6 GHz EHT network (11-22)"; what is still open: throughput at 160 MHz, MLO, roaming back, `Wi-Fi firmware capabilities: EHT no` vs the link report saying EHT.
- The driver refuses 6 GHz joins without SAE + MFP (`connect refused: 6 GHz with AKM ...`): the AP's 6 GHz SSID must be WPA3-Personal.
- Upstream scan 2026-11-23: #2884 (6 GHz networks behind a neighbour's beacon / MBSSID) is what finds a 6 GHz BSS that no 5 GHz neighbour report lists; #2674 (merged, scan dwell) and #2872 (WPA/WPA2 mixed) conflict with our centauri commits. Patch files for them are not made here: they are the other agent's driver. #2884 is the one that matters if the owner's 6 GHz AP is a secondary SSID.
