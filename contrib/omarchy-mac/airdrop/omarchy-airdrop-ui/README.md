# omarchy-airdrop-ui

AirDrop on the Omarchy desktop of the J716s: a bar widget with a panel, share hooks and keys, on top of the `omarchy-airdrop` service (`../omarchy-airdrop`, contract in `/Volumes/m5pro/bench/airdrop/integration/DAEMON-API.md`).

| | |
|---|---|
| Scope | `j716s` (any Omarchy 4.6 desktop with the `omarchy-airdrop` service) |
| Status | installed 2026-12-06; panel, bar icon, menu rows and helpers exercised on the live desktop against the demo service and read-only against the real one; keys registered but not pressed (see Open issues) |
| Install | `sudo contrib/omarchy-mac/airdrop/omarchy-airdrop-ui/install.sh --user NAME` (files with `install-item.sh`, then `configure.sh`; idempotent; the shell and Hyprland pick the edits up on their own, no restart needed) |
| Undo | `sudo contrib/omarchy-mac/airdrop/omarchy-airdrop-ui/install.sh --user NAME --remove` (removes the three marked blocks and the files). By hand: delete the `>>> omarchy-airdrop-ui` ... `<<< omarchy-airdrop-ui` blocks in `bindings.lua` and `omarchy-menu.jsonc`, remove `{"id": "rolo.airdrop"}` from `shell.json`, delete `~/.config/omarchy/plugins/rolo.airdrop/` and `~/.local/bin/omarchy-airdrop-{send,toggle,clipboard,screenshot,show-in-folder}`; or copy back `shell.json.pre-airdrop`, `bindings.lua.pre-airdrop`, `omarchy-menu.jsonc.pre-airdrop` (each is the file as it was before the first edit) |
| Upstream | none/personal. The plugin follows the shell's plugin contract (manifest, `qs.Ui` panel kit, `Commons.Translations` catalog, `Style.duration` motion) so it could go to plugins.omarchy.org |

## What it is

- **Bar widget `rolo.airdrop`** (`home/.config/omarchy/plugins/rolo.airdrop/`). The icon is the AirDrop mark drawn natively (dot, two rings open at the bottom): dim when not receiving, accent colour with the time left (`9:41`) while receiving, a wave through the rings while sending (outward) or receiving a file (inward) with the percent when the service reports one, struck through when the service is not running, a red dot for a request waiting for an answer, `!` for an error. Click opens the panel, right-click turns receiving on or off, middle-click picks files to send.
- **Panel**: Receive for 10 minutes (Everyone) as a switch, with the time left and Restart timer; requests ("iPhone wants to send IMG_1.HEIC, 2.4 MB") with Accept and Decline; nearby devices with icons (iPhone, iPad, Mac laptop or desktop), a click picks files and sends; Send file...; the last transfers with Show in folder. Keys: `j`/`k` move, `Enter` does, `t` receive, `r` look for devices, `s` send a file, `a` accept, `x` decline, `Esc` close.
- **Adapter** (`AirdropClient.qml`): the only code that knows the service. It watches `state.json` and calls the CLI (`receive`, `devices --json`, `send --json`, `accept`, `decline`). Setting `backend` (on the bar entry in `shell.json`, or in the plugin's settings) is `auto` (the service) or `stub` (a pretend service, `stub/omarchy-airdrop-stub`, with demo devices and no radio; also used by the tests).
- **Share hooks** (`home/.local/bin/`): `omarchy-airdrop-send FILE...` (the panel opens on "Send FILE to...", or, when the plugin is not loaded, the Omarchy menu lists the devices; `--to NAME` sends at once), `omarchy-airdrop-clipboard` (copied files, an image, a link as a `.webloc`, or text as a `.txt`), `omarchy-airdrop-screenshot [mode]` (Omasnap, then the device; `--last` sends the newest saved screenshot), `omarchy-airdrop-toggle [on|off]`, `omarchy-airdrop-show-in-folder` (Folio, through `org.freedesktop.FileManager1`).
- **Menu** (marked block in `~/.config/omarchy/extensions/omarchy-menu.jsonc`): four rows added to the service's Trigger > AirDrop (panel, clipboard, capture = screenshot and send, last shot), Trigger > Share > AirDrop (opens that menu), Trigger > Capture > Screenshot to AirDrop. The service's own rows (receive 10 min, stop, send file) are not repeated.
- **Keys** (marked block in `~/.config/hypr/bindings.lua`, all free in the live Hyprland when checked): `Super+Ctrl+Alt+A` panel (the Alt variant of `Super+Ctrl+A` Audio), `Super+Alt+A` receive on/off, `Super+Ctrl+Alt+S` send the clipboard (copy files in Folio with `Ctrl+C`, then this), `Super+Alt+C` screenshot, then pick the device.
- Not done: **Walker/Elephant provider** (neither is installed here; the Omarchy launcher searches the menu rows above, so "airdrop" finds them). A button on Omasnap's own screenshot toast is not possible: Omasnap is a compiled tool that fixes its Open and Edit buttons, so the screenshot key above is the way.

Settings (`barWidget` schema, shown in the shell's widget settings): `receiveMinutes` (1-60, default 10), `scanOnOpen` (`never`, `receiving` (default: look for devices on open only while Receive is already on), `always`), `backend`, and `cli` (path of an `omarchy-airdrop` elsewhere). The radio is only used when asked: opening the panel with Receive off never scans.

## Notes for the next person

- The notification daemon is the Omarchy shell, not mako; the helpers send their toasts with `omarchy-notification-send` (app `omarchy-action`, so they pass Do Not Disturb as one-line confirmations).
- Screenshot flow: Omasnap runs until the shot is saved or dismissed; the helper then takes the new file in `OMASNAP_SCREENSHOT_DIR` (default `~/Pictures/Screenshots`). Dismissing sends nothing.
- Everything a nearby device sends (its name, file names) is cleaned in `AirdropModel.js` and drawn as plain text.
- Two requests for the service are in `/Volumes/m5pro/bench/airdrop/integration/UI-REQUESTS.md` (devices as they are found, progress of a transfer in flight, cancel, state file removed on stop, extend semantics of `receive on`); the widget works without them.
- Re-running `install.sh` is safe: it keeps the first `*.pre-airdrop` copies and never edits a block twice. `install-item.sh`'s `*.before-omarchy-mac` copies of our own files are deleted again (no stock file lives at these paths).

## Tests

- `tests/test_model.js`: `node tests/test_model.js` (parsing and cleaning of the service's data, countdown, what the bar shows, device order and icons, events, paths, argv).
- `tests/test_scripts.sh`: the five helpers against a fake clipboard, panel, notifier, menu and screenshot tool and the stub service, in a scratch folder under `$XDG_RUNTIME_DIR` (needs a Linux userland: GNU find/sed/date). 34 checks.
- `tests/harness/`: the widget in a private headless sway (own runtime dir and D-Bus, software rendering, fake file chooser/notifier) for looking at it and taking screenshots without touching the live desktop; `run.sh up|shot|ipc|stub|files|log|down`. Needs `sway`, `grim`; a second compositor sharing the live runtime dir once took over the live document-portal mount, which is why it brings its own.
- `qmllint` (Qt 6.12, with the shell's own `.qmllint.ini`): clean.

## Open issues

- The keys were checked as registered (`hyprctl binds`) and the commands they run were run by hand; they were not pressed, because injected key events (`wtype`) trigger no Hyprland bind here, not even the stock `Super+Ctrl+B`.
- Keyboard handling in the panel (`j`/`k`/`Enter`/...) is the kit's `PanelKeyCatcher` and could not be driven in the headless harness (no keyboard focus without Hyprland's focus grab); mouse and IPC paths (`rolo.airdrop activate ROW`) were driven.
- The real file chooser (`omarchy-file-select`, the portal) was not run on the live desktop, only with a fake in the harness (it did run once against the harness's private bus and showed the portal's dialog). "Show in folder" did run live: Folio opened on the folder through `org.freedesktop.FileManager1` and was closed again.
- No send or receive over the air was run from this item: the radio belongs to the service's own tests. The widget was loaded against the real service read-only (state file) while its end-to-end test ran, and against the stub for everything that acts.
