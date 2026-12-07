# continuity/notifications

The iPhone's notifications as Omarchy notifications, and what it plays as an MPRIS player, over Bluetooth LE. No
Apple ID: ANCS (Apple Notification Center Service) and AMS (Apple Media Service) are the GATT services iOS offers to
any bonded accessory (watches, bike computers). The MacBook is the Notification Consumer.

- Scope: `generic`. Status: `staged`: protocol and D-Bus tests pass (fake BlueZ with an iPhone that answers as
  Apple's ANCS/AMS specifications describe, fake notification server); **not yet run against the iPhone** (taken
  away before pairing on 2026-12-07). Upstream: none/personal; could become an Omarchy package (nothing Mac-specific).
- `omarchy-iphone-notify` (python3 + python-gobject, both stock), user unit `omarchy-iphone-notify.service`.

## What you get

| iPhone | Desktop |
|---|---|
| New notification | Omarchy notification: summary = title, body = subtitle + message, app name from the iPhone ("Messages (iPhone)"), icon by app (Messages, Phone, Mail, WhatsApp, Telegram, ...; a category icon otherwise) |
| The iPhone's actions | Buttons with the iPhone's own labels: **Accept / Decline** on calls, **Clear** on most others (Perform Notification Action, positive/negative) |
| Incoming call | Critical, stays until handled; left to [calls](../calls/) when the hands-free link is up, so it is not shown twice |
| Notification removed on the iPhone | Closed on the desktop |
| Silent / important | Low / critical urgency |
| Now playing (AMS) | `org.mpris.MediaPlayer2.iphone`: title, artist, album, length, play state, position; play/pause/next/previous and volume up/down from the bar's media widget, the media keys and `playerctl -p iphone` |

Notifications already on the iPhone when it connects are not replayed (`SHOW_EXISTING=1` to show them). Closing a
notification on the desktop leaves it on the iPhone unless `DISMISS_CLEARS_PHONE=1`.

## How it connects

It advertises over LE with the ANCS solicitation, so the iPhone (central) connects to it the way it connects to a
watch; and when the iPhone is only up over Bluetooth Classic (calls, tethering), it asks BlueZ for the LE link to
the bonded iPhone (`org.bluez.Bearer.LE1.Connect`, at most every 2 minutes; BlueZ resolves the iPhone's private
address with the key from pairing). It subscribes to the Data Source before the Notification Source (as Apple's spec
asks), serializes Control Point requests and reassembles Data Source fragments. Only the paired device named as in
`IPHONE_NAME` (or `... iPhone`) is touched.

## iOS limits (by design of ANCS/AMS)

- No reply text, no images or app icons, no notification grouping: ANCS carries app id, title, subtitle, message
  (truncated to what we ask: 1024 bytes), date and up to two actions.
- The iPhone asks once, "Allow m5pro to receive your notifications?" ("Share System Notifications"); off in
  Settings > Bluetooth > (i) means nothing arrives.
- AMS: no artwork, no seeking to a position (skip forward/back only), volume only up/down.

## Install / Undo

```sh
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh notifications    # enables the user service
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove notifications
omarchy-iphone-notify --status          # the iPhone, LE / Classic link, ANCS and AMS seen or not
journalctl --user -u omarchy-iphone-notify -f
```
Installed: `/usr/local/bin/omarchy-iphone-notify`, `/usr/lib/systemd/user/omarchy-iphone-notify.service`
(`unit:omarchy-iphone-notify.service`). No BlueZ configuration change.

## Tests

`python3 -I tests/test_protocol.py` (packets, fragmentation, session logic, AMS state) and
`dbus-run-session -- python3 -I tests/test_dbus.py` (the daemon against a fake BlueZ/iPhone, notification server,
PipeWire telephony and MPRIS). `../bt-run-tests.sh` runs everything.
