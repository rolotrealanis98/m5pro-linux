# mission-control-check

Checks the live window pictures of Mission Control (`desktop.keys-gestures`).

**Finding (2026-11-24):** the gap-map row is out of date. The 2026-11-19 rebuild (`contrib/validated/desktop/omarchy-fixes/2026-11-19-mission-control-live.md`) already uses `ScreencopyView` on the GPU (`QT_QUICK_BACKEND=rhi`, own quickshell instance, service `mission-control.service` enabled and active). Live IPC status today: `gpu=true, windows=2, captured=2`, last animation 30 frames, 8 ms average, 8.9 ms worst; layers `mission-control` and `mission-control-bar` exist. Per the 2026-11-19 report, `grim` showed live pictures on the stage and in every workspace thumbnail, with no GPU client faults. The workspace-strip thumbnails capture once (`live: false`) and refresh every 1.2 s only for the current workspace: that is by design, not a missing feature. What is left is the owner's visual confirmation and the theme picker previews (software-renderer item, separate).

| | |
|---|---|
| Scope | j716s (Aurora GPU session) |
| Installed | `/usr/local/bin/m5pro-mc-check` |
| Install | `sudo contrib/omarchy-mac/install-item.sh mission-control-check` |
| Undo | `sudo contrib/omarchy-mac/install-item.sh --remove mission-control-check` |
| Upstream | none; the plugin itself is the existing `omarchy-fixes` item (Omarchy could take it as a shell panel) |

`m5pro-mc-check` is read-only. `m5pro-mc-check --open [FILE]` toggles the overview (the same call as Ctrl+Up), waits 2 s, prints the capture counts, saves a `grim` screenshot, and closes it.
