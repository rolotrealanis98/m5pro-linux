# continuity/pairing

`omarchy-iphone-pair`: one pairing of the owner's iPhone that every Bluetooth continuity item uses
([notifications](../notifications/), [calls](../calls/), [messages](../messages/), [hotspot](../hotspot/)). No Apple ID:
the iPhone sees this Mac the way it sees a watch or a car kit.

- Scope: `generic`. Status: `staged` (tests pass against a fake BlueZ; not yet run with the iPhone: it was taken
  away on 2026-12-07 before pairing). Upstream: none/personal.
- What it does: Pairable and Discoverable for 180 s over Bluetooth Classic, plus an LE advertisement that solicits
  ANCS (what watches send, so iOS lists the Mac and offers to share notifications). The pairing agent already on
  Omarchy (`bt-agent -c NoInputNoOutput`, user unit `bt-agent.service`) accepts the pairing. The first device that
  pairs and is named like an iPhone (`... iPhone`, or `IPHONE_NAME`) is marked Trusted and its name saved in
  `~/.config/omarchy-continuity/iphone.conf`; anything else that pairs in the window is reported and left untrusted.
  Discoverable goes back to off afterwards.
- `omarchy-iphone-pair --status`: paired / trusted / connected.

## Use

```sh
omarchy-iphone-pair            # then on the iPhone: Settings > Bluetooth > m5pro > Pair
omarchy-iphone-pair --status
```
Menu: Trigger > iPhone > Pair iPhone. If the iPhone still lists this Mac from an older pairing, forget it there
first (Settings > Bluetooth > (i) > Forget This Device): the Mac no longer has the matching key.

## Install / Undo

```sh
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh pairing       # or no item name: all five items
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove pairing
```
Installed: `/usr/local/bin/omarchy-iphone-pair`; written at first pairing: `~/.config/omarchy-continuity/iphone.conf`
(PRIVATE: the phone's name; not in the repo). Undo also: `bluetoothctl remove <iPhone address>` forgets the pairing.

## Tests

`dbus-run-session -- python3 -I tests/test_dbus.py` (or `../bt-run-tests.sh` for every item): fake BlueZ on a private
bus; a stranger and the iPhone pair during the window.
