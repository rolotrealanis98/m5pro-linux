# continuity/hotspot

One click from the Omarchy menu to the iPhone's Personal Hotspot: **Trigger > iPhone > Connect to iPhone hotspot**
(also Setup > Network > iPhone hotspot). Wi-Fi first with the saved password, Bluetooth tethering (PAN) when the
hotspot's Wi-Fi is not in range or not set up. NetworkManager does the work; nothing needs root.

- Scope: `generic`. Status: `staged`: tests pass against fake nmcli/bluetoothctl (Wi-Fi first, out of range,
  Bluetooth with the existing `bt-hotspot` profile or a new one, hotspot off on the phone, no iPhone, password) and
  the menu block's install/remove; **not yet run on the MacBook** (iPhone away; no Wi-Fi profile for the iPhone's
  hotspot is saved there yet). Upstream: Omarchy itself could take a generic "phone hotspot" row; none/personal now.
- `omarchy-iphone-hotspot connect | disconnect | status [--json] | set-password`.

## How it decides

1. Already on the hotspot (an active Wi-Fi connection to the hotspot's SSID, or a Bluetooth PAN link): says so.
2. A saved Wi-Fi profile for the SSID (the iPhone's name, or `HOTSPOT_SSID`) and the network seen within
   `HOTSPOT_WIFI_WAIT` seconds (12): `nmcli connection up` on it.
3. Else Bluetooth: the PAN profile for the paired iPhone's address (the existing `bt-hotspot` is reused), created
   as "iPhone hotspot (Bluetooth)" (autoconnect off, metered) if there is none. A profile with
   `ipv4.never-default yes` is reported, since it brings no internet route.
4. Fails with what to do on the iPhone.

New profiles are `connection.autoconnect no` (the Mac does not jump to the phone by itself) and metered.
`set-password` stores the hotspot password as an NM profile "iPhone hotspot" (NM keeps it root-only in
`/etc/NetworkManager/system-connections/`, PRIVATE).

## iOS limits

- Without an Apple ID there is no Instant Hotspot: the iPhone only offers its hotspot (Wi-Fi and Bluetooth) while
  **Settings > Personal Hotspot > Allow Others to Join** is on, or while that screen is open.
- The Wi-Fi password is typed once from that screen (`set-password`); the phone never shares it over Bluetooth.

## Install / Undo

```sh
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh hotspot          # also adds the menu block
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove hotspot
menu/install-menu.sh [--remove]                                           # the menu block alone, as the user
nmcli connection delete "iPhone hotspot" "iPhone hotspot (Bluetooth)"     # profiles it created
```
Installed: `/usr/local/bin/omarchy-iphone-hotspot`; menu rows `trigger.iphone*`, `setup.network.iphone-hotspot` in
`~/.config/omarchy/extensions/omarchy-menu.jsonc` between `>>> omarchy-continuity` and `<<< omarchy-continuity`
(backup `omarchy-menu.jsonc.before-continuity`). The block also carries the Call, Messages and Pair rows.

## Tests

`python3 -I tests/test_hotspot.py` (needs bash 4+: run on the MacBook or in the Arch container).
