# continuity/messages

The iPhone's messages on the desktop over Bluetooth MAP (Message Access Profile), the profile car kits use: a
notification for each new message with **Reply** and **Mark read**, the inbox from the menu or the CLI, and sending.
obexd (`bluez-obex`, installed by [`bluetooth-obex`](../../bluetooth-obex/)) is the MAP client.

- Scope: `generic`. Status: `staged`: bMessage and D-Bus tests pass (fake obexd as `doc/org.bluez.obex.*.rst`
  describes it: Client1, MessageAccess1, Message1 objects from MNS events, Transfer1); **not yet run against the
  iPhone** (taken away before pairing). Upstream: none/personal.
- `omarchy-iphone-messages` + user unit `omarchy-iphone-messages.service`.

## What it does

- While the iPhone is connected it keeps one MAP session (`CreateSession(address, Target=map)`, folder
  `/telecom/msg`). Messages already in the inbox are the baseline and are not announced.
- New message: obexd's notification server (MNS) adds a Message1 object; the daemon fetches the full text
  (Message1.Get into `$XDG_RUNTIME_DIR/omarchy-iphone/`, deleted after reading) and shows "Sender (number)" with the
  text. If the iPhone sends no MNS events, polling the inbox (`MAP_POLL_SECONDS`, default 60) finds them.
- **Reply** asks for the text (fuzzel) and sends an SMS bMessage to the sender with PushMessage to `outbox`;
  **Mark read** sets Message1.Read.
- obexd is started when the daemon starts, so its MNS record is there when the iPhone pairs or connects.
- CLI (talks to the daemon when it runs, else opens its own session):
  `omarchy-iphone-messages list [-n N] [--json]`, `send NUMBER TEXT...`, `reply HANDLE`.

## iOS limits (to confirm on the phone)

- The iPhone only offers MAP after **Settings > Bluetooth > (i) next to this Mac > Show Notifications** is on.
- iOS lists recent messages from the Messages app; iMessage threads appear as SMS-type messages. Group chats, media
  and reactions do not come through MAP.
- Sending: iOS is not known to accept MAP PushMessage from accessories other than CarPlay. The code sends a standard
  SMS bMessage and shows the iPhone's error if it refuses ("Message not sent: ..."): the first hardware test settles it.
- Mark read may be refused the same way (SetMessageStatus).

## Install / Undo

```sh
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh messages
sudo contrib/omarchy-mac/continuity/install-bluetooth.sh --remove messages
journalctl --user -u omarchy-iphone-messages -f
```
Installed: `/usr/local/bin/omarchy-iphone-messages`, `/usr/lib/systemd/user/omarchy-iphone-messages.service`
(`unit:omarchy-iphone-messages.service`). Needs `pkg:bluez-obex` (already on the MacBook).

## Tests

`python3 -I tests/test_bmessage.py` (bMessage parse/build, LENGTH, CRLF, UTF-8) and
`dbus-run-session -- python3 -I tests/test_dbus.py` (daemon + CLI against fake obexd, BlueZ, notifications).
