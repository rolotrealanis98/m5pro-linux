# external-displays

Hyprland side of HDMI / USB-C DisplayPort / Thunderbolt-dock displays on the J716s. Written offline; **untested on hardware** (the kernel side is `contrib/pending/io10/`, request `bench/requests/io10-1.md`).

- Scope: `t6050` (J716s). Status: prepared. Upstream: none (Omarchy-local).
- What it adds:
  - `~/.config/hypr/m5pro-extdisp.lua`: every output except the panel gets Hyprland's automatic scale (monitors.lua forces scale 2 on all outputs, which makes a 1080p screen unusable). The panel keeps its own rules (loaded later).
  - `~/.local/bin/m5pro-extdisp-audio`: a monitor with speakers becomes the default sound output while attached, the previous default comes back on unplug. `touch ~/.config/m5pro/extdisp-audio-off` disables it. Needs `wpctl`; uses `socat` for Hyprland's monitor events, else polls every 5 s.
- Install: `sudo contrib/omarchy-mac/install-item.sh --user NAME external-displays`, then add to `~/.config/hypr/hyprland.lua` right after `require("hypr.monitors")`: `require("hypr.m5pro-extdisp")`, and to `autostart.lua`: `o.launch_on_start("m5pro-extdisp-audio")`. Log out and in.
- Undo: `sudo contrib/omarchy-mac/install-item.sh --user NAME --remove external-displays`, drop the two lines.
- Already in Omarchy, nothing to add: hotplug and clamshell handling (`omarchy-hyprland-monitor-watch`, `-clamshell`), brightness, `omarchy-hyprland-monitor-scaling`.
- Not done on purpose: closed-lid use with an external display. The kernel sends nothing lid-related to the display engines (see `contrib/pending/extdisp-chain/README.md`, clamshell section), so lid close still suspends (`lid-sleep-s2idle`). Keep the lid open until a closed-lid capture exists.
- The internal panel is `eDP-1` or `eDP-2` (DCP numbering); an external one will be `HDMI-A-1` or `DP-n`. If Hyprland names the external output differently, `hyprctl monitors all` shows it.
