# N1 (J716s) Access-Point / Personal-Hotspot mode: what the firmware needs, and a Linux plan

2026-11-24. Offline read-only analysis (no hardware). Sources: macOS 27.3 DriverKit cache in `/Volumes/m5pro/bench/airdrop/dk/` (`wlanaci.dis` = WLANACIAdapter, `prime.dis` = AppleWLANPrime, `aci-cmd-table.txt`), firmware strings (`fw/ent-wfa.bin`, `ent-wma.bin`), driver `t6050/centauri_wifi.c`, airdrop-1/6 notes. Addresses are the macOS image addresses. Nothing copied from the disassembly beyond constants.

## Verdict

- **Reachable, and cheaper than AWDL on the control side.** The firmware has a complete AP stack (beacon generator, authenticator with WPA2 4-way and SAE, STA table, PS/DTIM, CSA, low-power hotspot). macOS drives it with 3 commands plus a handful of TLVs on **ACI interface index 4**. The host never installs keys and never runs a handshake.
- **Not a drop-in on the data side.** Per-client TX/RX rings are the unknown (same gap as AWDL M2). Control plane can be built and unit-checked offline; beacon-on-air, association and traffic need an attended boot.
- No existing notes in `contrib/pending/wireless/` mention AP (grep: only a USB-dongle table row).

## 1. Interface, create, start, stop

**Interface index 4 = Hotspot/SoftAP** (0 STA, 1 AWDL, 2 NAN; 3 not identified). Evidence: `ACIHotspotAdapter::configureInterface` (0x180a089bc) writes the header word at 0xc as 0x0400 (ifidx byte 0x0d = 4); same in `startInterface` (0x180a08b2c), `stopInterface` (0x180a09408), `setHiddenMode`, `setCsaConf`, `disconnectClient`, `setVendorIE`. Header layout is the Linux one (0x0d ifidx, 0x10 u16 length, 0x14 u32 command).

| Step | Command (id) | ifidx | Payload | Evidence |
|---|---|---|---|---|
| Configure | ConfigureInterface (1) | 4 | 6-byte MAC, total length 30 | `configureInterface` 0x180a089bc: len 0x1e, MAC copied to 0x18 |
| Start | StartInterface (2) | 4 | 5-byte prefix + TLVs (below) | `startInterface` 0x180a08b2c: cmd 2, length starts 0x1d, += 0x35 for TLV 0xf708, += len+4 for TLV 0x139 |
| Stop | StopInterface (3) | 4 | none (length 24) | `stopInterface` 0x180a09408 |
| Hidden toggle (running) | SetInterfaceConfiguration (0xc) | 4 | TLV 0xf706, len 1, value 0/1 | `setHiddenMode` 0x180a0a7f4 (length 29) |
| CSA | AciApChannelSwitch (0x130001) | 4 | 0x1f bytes: count, channel byte, AciChannelData at 0x1a | `setCsaConf` 0x180a0ada4 |
| Kick client | AciApDisconnectClient (0x130000) | 4 | MAC(6) + reason u16, total 0x20 | `disconnectClient` 0x180a0959c |
| Client list | GetInterfaceConfiguration (0xd) | 4 | reply TLV 0xf705 entries of 10 bytes (MAC + 4) | `getSTA_LIST` 0x180a08... (finds TLV 0xf705) |
| Vendor/extra IEs | AciSetVendorSpecificIe (0x1c) | 4 | u8 frame-type mask (1<<fwFrameId) at 0x18, IE bytes from 0x19 | `setVendorIE` 0x180a0b038 |
| Per-peer cfg | AciApPerPeerCfg (0x130005), AciApConfigLphs (0x130002), AciApForceLphsActiveState (0x130003), AciApSendVsActionFrame (0x130004) | 4 | not decoded (EMLSR/LPHS, action frames) | cmd table |

**StartInterface payload** (macOS `startInterface`):
- **Prefix, 5 bytes = `{iftype=4, AciChannelData[4]}`.** AWDL sends `02 06 00 00 00`, station `00 0b 00 00 00`; so byte 0 is the interface type (0 STA, 2 AWDL, 4 AP) and bytes 1-4 are `AciChannelData` from `Apple80211ChannelToACI` (0x180a12378): byte1 = the channel as given (the primary channel), byte2 = band in bits 0-1 (0 = 2.4, 1 = 5, 2 = 6 GHz) | width in bits 2-3 (0 20, 1 40, 2 80, 3 160), byte3 = a field of findCenterChan's mapping (0 at 20 MHz), byte4 = the center channel (0 at 20 MHz). (Corrected 2026-11-24 from 0x180a12374: `strb w21,[x19]` stores the channel first; at 20 MHz bytes 3-4 stay 0, so channel 6 = `04 06 00 00 00`, channel 149 = `04 95 01 00 00`.) This is the same band/width encoding the Linux driver already uses for scan entries.
- **TLV 0xf708, length 49** (written at 0x180a08c4c; tag u16 LE, length u16 LE, values back to back). Value offsets:

| Off | Meaning | Source |
|---|---|---|
| 0-31 | SSID bytes (up to 32) | memcpy from network_data+0x20 |
| 32 | SSID length | network_data+0x1c (fails if > 32) |
| 33 bit0 | hidden SSID | network_data flags bit 9 |
| 34-35 | u16 0x0bb8 (3000), constant (likely idle/keepalive ms) | immediate |
| 36-37 | beacon interval (TU): 100 if flag bit 8, else the value set by `setBeaconInterval` | state+0x10 |
| 38 | **auth type**: 0 for open/WPA2-PSK, **3 for SAE/transition** | same enum as Linux `CONNECT_AUTH_SAE` |
| 39 | DTIM period | `setBeaconDTIMPeriod` (state+0x18) |
| 40 | state+0x12 byte (likely max clients/other AP param; unconfirmed) | |
| 41 | cipher: **4 = CCMP** | matches Linux `CONNECT_CIPHER_CCMP` |
| 42-45 | **AKM bitmap, bit = 1 << AKM**: 0x10 PSK (AKM 4), 0x100 SAE (AKM 8), 0x110 transition | matches Linux `CONNECT_AKM_PSK/SAE` |
| 46 | extra security byte (set for WPA2 case; MFP-related, unconfirmed) | |
| 47 | 1 when auth has 0x1000 (SAE) bit and network_data+0x6e2 == 2 (probably H2E/PWE) | |
| 48 | network_data+0x6e4 (unknown byte) | |

  Open network: offsets 38-48 left 0 (auth 0, no AKM).
- **TLV 0x139 (313)**, length = 2 + n: `[u16 n][n bytes]`, only when network_data+0x44 (n) is non-zero, bytes from network_data+0x50. **This is the same TLV the Linux station connect uses for the SAE password** (`append_tlv(.., 313, ..)` at centauri_wifi.c:1832). So the AP credential (SAE password, and presumably the WPA2 passphrase) goes to the firmware in TLV 313. The earlier guess "RSN IE" is wrong: no RSN element is sent for the AP.
- Anything else (beacon IE bundle, HT/VHT/HE caps, extended caps, WNM) is built by the firmware (`BCNGEN`, `Builder_Ap*` in the `_wfa` assert db). Extras (Apple vendor IE, network-info IE, extended-capabilities IE) go through 0x1c per frame type; `programAppleVendorIE` (prime 0x180359d60) and `setSoftAPWiFiNetworkIe` use it.
- Host sequence in `AppleWLAN80211Hotspot::hotspotStart` (prime 0x1803595ec): reject if SSID > 32 or vendor IE too big, `startInterface`, `setMaxAssoc`, program vendor IE, `setConcurrencyState`, then `enableAPInterface` (a no-op in ACIHotspotAdapter, 0x180a0a3d8), power-save policy. `configureKeepAlive` (0x180a09e34) sends SetInterfaceConfiguration with TLV 0xf701 (len 9) on ifidx 4. Extra interface-config TLVs on 4: 0xf703 (len 4), 0xf707 (len 6, beacon duty cycle), 0xf70a (read LPHS state), 0xf704 (read channel), 0xf706 (hidden).
- `setMaxAssoc`, `setChannel`, `enableAPInterface`, `resetSecuritySettings` in ACIHotspotAdapter are host-side no-ops/stores; max clients is host-enforced (`setMaxAssoc` stores, `AppleWLAN80211Hotspot::setMaxAssoc` prime 0x180359c08 counts clients).

Firmware side of the same flow (ent-wfa `_wfa` strings): `ap_command_handlers.c` `SAP_CMD_InterfaceStartStep1Complete`, `ap_cm.c` (`APCM_*` peer/connection manager, `APCM_StopInterfaceAllStaDisconnected`), `ap_mlme.c` (`APMLME_SmSendAuthResp`), `ap_channel_switch.c`, `ap_lphs.c`, `BCNGEN_Bind`, `BEACON_MANAGER_*`, `beacon_dtim_handler.c`, `SAP_MANAGER_*`.

## 2. Keys, handshake, events, data

- **Firmware runs everything.** `ap_authenticator.c` contains `Auth_Config`, `Auth_GeneratePmkOrPt` (PMK from passphrase+SSID, or SAE PT), `Auth_BuildKeyData` (EAPOL key data incl. GTK), `Auth_ActionRekeyDone`, `AUTH_HandleEvent`; plus SAE (`APMLME_SmSendAuthResp`, `Builder_BuildSaeCommit/Confirm`, `Auth_Config: Failed to init SAE CC context`) and `Builder_ApAuthResponseFrame`/`Builder_ApAssocResponseFrame`. Error enum names include `AciWifiSecurity4WayHandshakeTimeout`, `AciWiFiGroupKeyTimeOut`, `AciWifiMicFailure`.
- **Host does not install keys.** `AppleWLAN80211Hotspot::setCIPHER_KEY`, `setRSN_CONF`, `setSTA_AUTHORIZE` (prime 0x18035d938, 0x18035d874, 0x18035d9fc) all log "sap: ... not supported". ACIHotspotAdapter has no setKey; `AciSetMasterKey` (0x30000) is only sent by `ACIConnectionAdapter::setKey` (station). There is no per-peer PTK or group-key command for the AP.
- **Linux consequence:** advertise `NL80211_EXT_FEATURE_4WAY_HANDSHAKE_AP_PSK` and `NL80211_EXT_FEATURE_SAE_OFFLOAD_AP` (both exist in `/Volumes/m5pro/wt/ane2293/include/uapi/linux/nl80211.h`, cfg80211 `crypto.psk` / `crypto.sae_pwd`). hostapd then hands over the key material and never runs EAPOL.
- **Open question (PSK form):** cfg80211 hands WPA2-PSK as a 32-byte PMK, macOS hands the passphrase in TLV 313. Unknown whether the firmware accepts a raw 64-hex/32-byte PSK there. Fallbacks: SAE-only (WPA3, password is passed as-is: exact match with macOS), or a private channel (debugfs/vendor command) for the passphrase.
- **Events** (id = 0x80000000 | n, header ifidx byte 4; the AP table overlaps the system table, e.g. 0xb is `AciEventApInterfaceStopped` here and `AciEventGetVersionComplete` for ifidx 0, so route by ifidx):
  - 0x08 `AciEventApPeerAssociated`, 0x33 `AciEventApPeerConnectionStart`: informational in macOS (`ACIEventAdapterHotspot::processEvent` 0x1809d1ae0 logs them).
  - 0x09 `AciEventApPeerConnected`: client authenticated and ready. Payload: MAC at 0x18 (event length >= 0x20). Maps to STA arrive.
  - 0x0a `AciEventApPeerDisconn`: u16 reason at 0x18, MAC at 0x1a (len >= 0x20). Maps to STA leave.
  - 0x0b `AciEventApInterfaceStopped`, 0x34 `AciEventApChannelSwitchComplete`, 0x54 `AciEventLphsSmTransition` (len >= 0x19, state byte at 0x18), 0x58 `AciEventApSendVsActionFrameComplete`, 0x59 LP-EMLSR unicast no-MU-RTS.
  - Where the client's assoc-request IEs (HT/VHT/HE caps, needed for `NL80211_STA_*` info and `cfg80211_new_sta` ies) come from is not found: `getSTAIeList` is a stub. Not required for first light (use `cfg80211_new_sta` with minimal info).
- **Data path (unknown).** macOS opens separate Skywalk transfer rings per interface and per logical link: `AppleWLANDataTxSubmissionQueueHotspot::attachIPCRing` (prime 0x1803a7334) builds ring-open params `{u8 interfaceId, u8 link type, 6-byte client MAC/link id}` (and `dequeueMCPackets` = a separate multicast queue), `AppleWLANDataRxCompletionQueueSoftAP[Forwarding]`, `AppleWLANLogicalLinkHotspot`. The Linux driver has one RX ring (12) and one TX ring (25) for the station and its TX descriptor metadata is only `6<<27` (relative expiry mode, bits 27-29) | `4<<15` (3-bit field at bit 15, from `AirshipDataPacket::setAbsoluteExpirationTime`'s `ubfiz #15,#3`, likely the access category). **Neither field names an interface or peer**, so AP/AWDL TX and RX need the ring-open message for a link (Linux `data_ring_open`, `alpha_message`, centauri_wifi.c:2490) worked out from `attachIPCRing` and the ring manager it calls. Same blocker as AWDL M2; solve once for both.

## 3. Concurrency (STA + AP)

- Firmware is multi-role: DMRS scheduler (`dmrs_ahs.c`, `DMRS_RPU_SuspendRole`, `APCM_ACTIVITY_TYPE_CONNECTION`), `link_interface_manager.c`, `INTERFACE_MANAGER_*`, per-role activity timers. No fixed "same channel only" string found. M1b already showed AWDL windows on channel 6 beside the station on 149.
- macOS policy (host, IO80211DriverKit strings): "HostAP/AWDLConcurrency invalid", "HostAPd and NANConcurrency maybe invalid", `recommendHostapBandForHostapNANConcurrency`, "non social preferred chan(%d) ... Do not recommend ... for softAP chan", `APPLE80211_M_SWITCH_SOFTAP_BAND_P2P_CONCURRENCY`, "SKIPPING ReAssociation; Active SoftAP link", `WCLNetManager::checkIfNeedToLeaveDueToSapActive`, "LPHS: SoftAP low power NOT allowed due to concurrency". So STA+AP is allowed, macOS steers the AP channel (to AWDL social channels / the infra channel) and does CSA when the station roams. `AppleWLAN80211Driver::setConcurrencyState` (prime 0x180354458) is a host bitmask only (state+0xf8), no firmware command. Platform gate: sysctl-style property `wlan.hostAP.supported`.
- No interface-combination numbers in the firmware strings or in `system_caps` that were decodable (TLVs 0xfa00 19 B `78b46400c4c4b5b5b5ff010f00000201000600`, 0xfa06 14 B `02020100e8030110101020020101` are unmapped; worth decoding via `ACISystemAdapter` readers at wlanaci.dis near 0x1809b9984).
- Plan: advertise `{STA<=1, AP<=1}` with `num_different_channels = 1` first (same channel as station, like most Linux drivers) and raise to 2 only after an attended MCC test. A CSA hook (`AciApChannelSwitch`) is needed when the station roams.

## 4. Linux plan

**Kernel (`t6050/centauri_wifi.c`, currently one hard-wired STA vif, `interface_modes = BIT(STATION)` at :2819, `command_ifidx` global at :871, `aci_allowed` allows only ifidx <= 2 at :2673):**

| Piece | cfg80211 op | ACI mapping | Size |
|---|---|---|---|
| Per-command ifidx plumb: `command_ifidx` argument instead of the probe global; `aci_allowed` extended to ifidx 4 / group 19 | | header 0x0d | ~60 lines |
| Event router by ifidx byte (header 0x0d) so AP events never drive the station state machine | | events 0x80000008-0x0b, 0x33, 0x34, 0x54, 0x58 | ~120 |
| AP vif create/remove | `add_virtual_intf`/`del_virtual_intf` (IFTYPE_AP), `iface_combinations` | ConfigureInterface(4, MAC) once, Stop on remove | ~250 (incl. second netdev, MAC generation) |
| Start/stop AP | `start_ap`, `stop_ap` | StartInterface(4, prefix, 0xf708, 0x139); StopInterface(4); wait AciEventApInterfaceStopped | ~250 (channel to AciChannelData reuse of the scan encoder; auth/akm/cipher from `crypto`, hidden from `hidden_ssid`, interval/DTIM) |
| Beacon change | `change_beacon` | hidden: 0xc + TLV 0xf706; extra IEs: 0x1c per frame type; else restart | ~80 |
| Stations | `del_station` (deauth/disassoc) | AciApDisconnectClient (0x130000) | ~40 |
| Station info | `get_station`, `dump_station`, `cfg80211_new_sta` on event 9, `cfg80211_del_sta` on event 10 | event payloads; list via 0xd + TLV 0xf705 | ~120 |
| Keys | none: advertise AP_PSK/SAE_OFFLOAD_AP, `add_key` returns 0 | no ACI command exists | ~10 |
| Channel switch | `channel_switch` (CSA) | AciApChannelSwitch (0x130001) | ~60 |
| **Data path** | per-vif netdev TX/RX demux | **unknown**: ring-open for interface 4 and per-client links | **~400-600 + RE** |
| Total | | | **~1.2-1.6k lines C + a few days of ring RE** |

**Offline now (no hardware):**
1. `aci-probe.py`: add ifidx 4 builders (`ap-configure MAC`, `ap-start --ssid --chan --akm open|psk|sae --pass`, `ap-stop`, `ap-hidden`, `ap-kick`, `ap-sta-list`) with a `fw_check` style validator and `--dry-run` hex output (about 200 lines Python, same shape as the AWDL work).
2. Kernel: `aci_allowed` for ifidx 4 behind `aci_debug` (small patch), and the AP cfg80211 ops written and compile-tested against the existing driver (no boot). Firmware TLV parser rules for AP: read the firmware's `SAP_CMD_InterfaceStart*` handler in `ent-wfa.bin` like airdrop-6 did for 0xff04, to learn which TLVs/lengths yield a status 347-style refusal before a live test (UMAC image, Ghidra project already at `bench/airdrop/tlv347/gproj/umac`).
3. Decode the unmapped system-caps TLVs (0xfa00/0xfa06) and the `attachIPCRing` params.

**Needs an attended boot (hardware, second path in, Wi-Fi watchdog; the AWDL runs froze the machine once and halted the firmware once):**
1. ConfigureInterface+StartInterface on ifidx 4 open network, channel = current station channel (149): expect status 0 and a beacon seen by a phone/second radio.
2. WPA3-SAE start (TLV 313 password), then WPA2-PSK with passphrase vs raw PMK, to settle the open PSK-form question.
3. Client association: event 9/10 payloads, `AciApDisconnectClient`.
4. Data path (blocked on ring RE), then 2-channel concurrency and CSA on station roam.

## Unknowns (ranked)
1. AP data rings (ring-open message fields, per-client link, RX demux, TX metadata link field).
2. WPA2 credential form (passphrase vs 32-byte PMK in TLV 313); semantics of start-value bytes 40, 46, 48 and the 3000 constant.
3. Firmware-side limits: max clients, same-channel rule, 6 GHz AP (macOS has band logic; unverified), DFS, AP when station off-channel.
4. Client assoc IEs (HT/VHT/HE capabilities) delivery; whether `AciApPerPeerCfg` is required for each client.
5. ifidx 3 identity (probably NAN data) and any extra TLV the firmware requires (status 347-style parse failure risk, mitigate with offline check item 2).
