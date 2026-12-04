# Lid-open wake

**2026-11-25:** lid close now suspends (s2idle), so a lid open is a resume and Omarchy lights the panel itself. This item still covers lid closes that only lock: docked (`HandleLidSwitchDocked=ignore`) or the lock-only undo.

**Problem (2026-11-24):** opening the lid left the panel dark; a key press was needed.

**Cause:**
- Lid close only locks here (`/etc/systemd/logind.conf.d/50-m5pro.conf`: lock, no suspend, until lid/key wake from s2idle is proven).
- Omarchy's lock blanks the panel 5 s after locking.
- Omarchy relies on the resume from suspend to light it again. Its lid-open binding (`omarchy-hyprland-monitor-clamshell`) sends DPMS on only when it re-enables a clamshelled panel.
- So with no suspend, nothing turned the panel back on.

**Fix:** Omarchy's lid-open switch binding is replaced by `m5pro-lid-open`. The script:
- runs `omarchy-system-wake`, which turns the panel on, restores the keyboard backlight and runs the stock clamshell action;
- nudges the cursor one pixel and back, so the lock screen runs its own wake: Touch ID listens again and the blank timer restarts.

| | |
|---|---|
| Scope | j716s (any Mac whose lid locks without suspending) |
| Installed | `~/.local/bin/m5pro-lid-open`, the snippet appended to `~/.config/hypr/bindings.lua` |
| Install | `install -m755 m5pro-lid-open ~/.local/bin/`, then append `bindings-snippet.lua` to `~/.config/hypr/bindings.lua` (Hyprland reloads it) |
| Undo | delete the snippet's lines from `bindings.lua` and `~/.local/bin/m5pro-lid-open` |
| Upstream | Omarchy: `omarchy-hyprland-monitor-clamshell` (or the lid-open binding) could run `omarchy-system-wake` when the lid opens with no resume. Not submitted (owner's rule: nothing goes upstream for now) |

Once lid close suspends again (s2idle with a lid wake proven), the stock path works and this item can go.
