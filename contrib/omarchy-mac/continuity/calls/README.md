# continuity/calls

Phone calls through the paired iPhone with the MacBook as its hands-free device (what a car kit is): answer,
decline, hang up and dial from the desktop, call audio on the MacBook's speakers and microphone. No Apple ID.

- Scope: `generic` (the HFP part needs SCO in the Bluetooth driver: the J716s kernel has it since btcentauri commits
  a1b1d7a77a36/643a8c735a86). Status: `staged`: logic and D-Bus tests pass (fake PipeWire telephony laid out as
  `spa/plugins/bluez5/telephony.c` does, shims for pw-dump/pactl/pw-loopback/wpctl); the BlueZ/WirePlumber
  configuration is **already on the MacBook** since 2026-12-07 (see below); **no call made yet** (iPhone not paired).
  Upstream: the WirePlumber role is a candidate for aurora-silicon (replace the stale a2dp-only
  `99-asahi-j716-bluetooth.conf`); the rest none/personal.

## Pieces

| Piece | Why |
|---|---|
| `/etc/systemd/system/bluetooth.service.d/continuity-hfp.conf`: `bluetoothd -P hfp` | BlueZ 5.88 has its own HFP Hands-Free plugin that takes the call link and its SCO audio, which nothing on the desktop plays. With it off, PipeWire's native backend registers the Hands-Free profile. |
| `~/.config/wireplumber/wireplumber.conf.d/99-continuity-hfp-hf.conf`: `bluez5.roles = [ a2dp_sink a2dp_source hfp_hf ]`, mSBC on | `/usr/share/wireplumber/wireplumber.conf.d/99-asahi-j716-bluetooth.conf` limits the roles to A2DP ("btcentauri has no SCO"), which the current kernel no longer is. Only the **HF** role is added: AirPods and other headsets need the AG role, which stays off, so nothing ever moves them to a headset profile (Pods keeps their mic). |
| `omarchy-iphone-call` + user unit `omarchy-iphone-call.service` | Desktop side of `org.pipewire.Telephony` (PipeWire's HFP call control on the session bus). |

## What you get

- **Incoming call**: critical notification "Incoming call: Name (number)" with **Answer / Decline**; "Call waiting"
  (Answer holds the current call) during a call.
- **In a call**: "On a call: Name" with **Hang up / Mute** (mutes only the call's microphone path) and, when the
  audio stayed on the iPhone, **Audio on this Mac** (AudioGatewayTransport1.Activate).
- **Audio**: while a call is up, the iPhone's card is switched to its hands-free profile (and back afterwards) and two
  `pw-loopback`s link the caller's voice to the default output and the default microphone to the iPhone
  (`media.role=Communication`). CVSD, or mSBC wideband when both ends agree (PipeWire picks it).
- **Dial**: Trigger > iPhone > Call… or `omarchy-iphone-call dial [NUMBER]` (`+52 55 1234-5678` style is cleaned).
- **Bar**: `omarchy-iphone-call status --waybar` (`{"text":"2:31","class":"active",...}`); state file
  `$XDG_RUNTIME_DIR/omarchy-iphone/call.json`.
- CLI: `omarchy-iphone-call answer | decline | hangup | mute | audio-here | dtmf 1234 | status`.

## iOS limits

- Calls go through the iPhone's own phone line. CallKit apps (WhatsApp, FaceTime audio) use the same Bluetooth route
  on iOS, so their audio should come here too; not tested yet.
- No contacts sync here (PBAP is not implemented): the caller name comes from the iPhone's caller ID over HFP and, for
  the ringing toast, from ANCS ([notifications](../notifications/)).
- iOS decides where the audio goes when a call starts on the phone itself; "Audio on this Mac" asks for it.

## Install / Undo

```sh
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --restart calls   # restarts only with no BT audio connected
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove --restart calls
```
Undo by hand: `sudo rm /etc/systemd/system/bluetooth.service.d/continuity-hfp.conf && sudo systemctl daemon-reload &&
sudo systemctl restart bluetooth`, `rm ~/.config/wireplumber/wireplumber.conf.d/99-continuity-hfp-hf.conf &&
systemctl --user restart wireplumber`, `systemctl --user disable --now omarchy-iphone-call`. Backup of the untouched
`/etc/bluetooth/main.conf`: `main.conf.before-continuity`.

On the MacBook since 2026-12-07 09:47 (put on by hand, the installer recognises and replaces them): the drop-in and
the WirePlumber file above; bluetoothd and WirePlumber were restarted then with no Bluetooth audio connected. After:
Handsfree UUID registered by PipeWire, `bt-agent` re-registered, speaker (sgv2) and Dante nodes unchanged.

## Tests

`python3 -I tests/test_logic.py` (numbers, views, audio routing on `fixtures/` pw-dump/pactl JSON) and
`dbus-run-session -- python3 -I tests/test_dbus.py` (daemon + CLI against fake telephony, notifications, shims).
