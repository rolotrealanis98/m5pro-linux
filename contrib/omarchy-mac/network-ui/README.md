# network-ui

Test plan and read-only tools for `desktop.network-ui`: the Bluetooth panel pairing flow, and the Wi-Fi backend rule for the N1.

**Wi-Fi backend audit (2026-11-24, read-only; `m5pro-wifi-backend-audit` repeats it):**
- NetworkManager 1.58 with its default `wifi.backend=wpa_supplicant`; wpa_supplicant 2.12 runs (D-Bus activated, unit disabled by design); `iwd` 3.12 is installed (explicit) but disabled and inactive; `systemd-networkd` inactive.
- The N1 driver (`apple_centauri_t6050`) is connect-only (`connect` in the wiphy commands, no `authenticate`/`associate`) with `4WAY_HANDSHAKE_STA_PSK` and `SAE_OFFLOAD`: the firmware does the handshake. Live link: WPA3-SAE, CCMP, PMF on, 2.4 GHz now, 6 GHz enabled by the country IE.
- Omarchy 4.5's rules: `hardware/network.sh` disables `iwd` and retires networkd; the Broadcom rule (`fix-brcmfmac-supplicant.sh`, `feature_disable=0x82000`) returns early on Apple Silicon (`omarchy-hw-aarch64-apple`) and the N1 is not brcmfmac. `/etc/modprobe.d/brcmfmac.conf` does not exist. Conclusion: the rule fits; nothing to change. Running iwd on this driver is untested and not recommended (two supplicants); `iwd` could be removed (`pacman -R iwd`, nothing requires it) but is harmless disabled.
- The open-network and `pmf=1` behaviour in the ledger row is from 2026-11-08 and unchanged.

**Bluetooth panel pairing UX (what to test and why):**
- The panel pairs with `omarchy-bluetooth-device pair`: `timeout 20s bluetoothctl pair MAC`, then trust, then connect. There is no pairing agent in that call and no passkey UI.
- Expected to work: "just works" devices (headphones, AirPods, mice).
- Expected to fail or time out at 20 s: devices that need a code (keyboards, phones with a numeric comparison). Unverified; this is the test.
- The controller reports `Discoverable: no`, `Pairable: no`: a phone cannot start a pairing with the Mac, and the panel has no control for it. `m5pro-bt-visible` opens that window for N seconds with an agent, then restores.
- Only the owner's AirPods are paired (`Paired/Trusted yes`, not connected at the audit).

| | |
|---|---|
| Scope | generic (Omarchy 4.5 shell + BlueZ 5.88); the Wi-Fi audit is t6050 |
| Installed | `/usr/local/bin/m5pro-wifi-backend-audit`, `m5pro-bt-check`, `m5pro-bt-visible` |
| Install | `sudo contrib/omarchy-mac/install-item.sh network-ui` |
| Undo | `sudo contrib/omarchy-mac/install-item.sh --remove network-ui` (`m5pro-bt-visible` restores its own changes on exit) |
| Upstream | Omarchy: the Bluetooth panel could register a BlueZ agent while open and offer "make discoverable"; not submitted (nothing goes upstream for now) |
