# True Tone and a Night Shift schedule

macOS-style True Tone for the J716s panel (the screen's white follows the colour of the room's light) and a Night
Shift schedule that drives Omarchy's own Night Light. One small user service, `m5pro-colour`.

**Scope:** J716s (MacBook Pro M5 Pro) with Omarchy/Hyprland. True Tone needs the kernel branch `j716s-xdrcolor`
(`white_point_matrix` on the DCP); on a kernel without it the service runs the schedule only. Status: built and
dry-run on the J716s (sensor read, matrices computed, nothing written); the write path and the look of it are
attended tests (`bench/requests/xdr-color-1.md`).

## How it works

- **Night Shift = Omarchy's Night Light, unchanged.** hyprsunset sets a CTM through Hyprland's CTM protocol;
  Hyprland puts it on the CRTC's DRM `CTM`; appledrm sends it to the DCP as the location 9 colour matrix
  (`set_matrix`, A473 on firmware 27.3) followed by brightness correction 1.0 (A478), which is what macOS sends after
  each Night Shift and True Tone matrix. The kernel already sends that pair (identity) after every mode set on the
  daily, and the firmware accepts it.
- **True Tone = a white point after the CTM, in the kernel.** The ambient light sensor already reports the room's
  colour temperature (`aop_als` `in_colortemp_input`, Kelvin from the Redbird sensor's own report, next to the lux).
  The service moves the panel's white part of the way towards it (default: half the distance in mireds, never
  warmer than 5000 K or cooler than 6800 K, full effect above 30 lux, held below 3 lux where the sensor's colour is
  noise), ramps at 6 mired/s (a whole indoor shift takes 10-20 s), and writes a Bradford chromatic adaptation
  matrix (linear Display P3, white normalised to 1) to `/sys/class/backlight/apple-panel-bl/device/white_point_matrix`.
  The kernel multiplies it with the compositor's CTM before `set_matrix`, so Night Light and True Tone stack the way
  macOS stacks them (one matrix to the DCP) and neither needs to know about the other.
- **Schedule:** at the schedule's start and end the service calls `omarchy-shell nightlight enable|disable`, so the
  bar indicator and the menu row stay right; a manual toggle in between holds until the next boundary (as on macOS).
  Modes: `custom` (default 22:00-07:00), `sunset` (sunset to sunrise, computed locally from `latitude`/`longitude`
  in the config, no network), `off`. Note: Omarchy's `~/.config/hypr/hyprsunset.conf` has an identity profile at
  07:00, so hyprsunset itself also returns to identity at 07:00.

## Toggle, tune, undo

- Omarchy menu > System > "True Tone" and "Night Shift schedule" (check mark = on), or
  `m5pro-colour truetone on|off|toggle|status`, `m5pro-colour schedule on|off|toggle|status`, `m5pro-colour status`.
  Both off = service disabled. Stopping the service puts the white point back to the panel's own.
- Tune: `~/.config/m5pro-colour/config.toml` (re-read within a second): `strength`, `min_k`, `max_k`, `schedule`,
  `night_from`, `night_to`, `latitude`, `longitude`; the rest (`full_lux`, `hold_below_lux`, `tau_s`,
  `rate_mired_per_s`, `deadband_mired`, `method` = `bradford|diagonal`, `matrix_space` = `linear|encoded`) at the top
  of `~/.local/bin/m5pro-colour`.
- Watch: `journalctl --user -u m5pro-colour -f`. Safe test without writing: `m5pro-colour run --dry-run`.
- Install: `sudo bash install.sh rolo` (udev rule `90-m5pro-colour.rules` gives the `video` group write access to
  `white_point_matrix`, the service, the config, two menu rows). Undo: `sudo bash install.sh --uninstall rolo`.

## P3 (not installed by this item)

The panel is Display P3 and appledrm tags untagged RGB as P3-D65, so the DCP shows the compositor's values
unconverted. Hyprland's default monitor preset is `srgb`, which sends sRGB values unconverted: sRGB content shows
oversaturated on this panel. `cm = "dp3"` in the panel's monitor rule (`~/.config/hypr/m5pro-dcp.lua`) makes
Hyprland convert sRGB content to P3 and pass P3-tagged content through, as macOS does. The daily already runs
10-bit, so Hyprland already uses its FP16 work buffer; the change only adds the gamut conversion. Attended step in
`xdr-color-1.md`.

## Upstream

- Kernel: the `white_point_matrix` attribute and the EDR read-out (`edr_headroom`) are local
  (`j716s-xdrcolor`). Upstream target aurora-silicon/linux (drm/apple), after the attended test.
- Omarchy: a schedule for Night Light and a True Tone toggle would belong in the shell's nightlight service; not
  proposed yet.

## Limits / unverified

- Whether the DCP applies the location 9 matrix to linear light (assumed, as macOS's matrices are linear) is not
  measured; `matrix_space = "encoded"` with `method = "diagonal"` is the fallback if whites look right but greys
  look off.
- macOS's own True Tone curve (strength per lux and per room colour) is not traced; the defaults are a starting point.
