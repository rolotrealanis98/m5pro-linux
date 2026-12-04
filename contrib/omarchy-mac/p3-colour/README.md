# P3 colour on the panel

The J716s panel is Display P3. appledrm tags untagged RGB surfaces on the panel as P3-D65 (its EDID says the same),
so the DCP shows the compositor's values unconverted. Hyprland's default monitor preset is `srgb`, which also sends
sRGB values unconverted: sRGB content (most of the desktop and the web) shows oversaturated. macOS converts sRGB
content to the panel's P3 (ColorSync). `cm = "dp3"` makes Hyprland do the same and pass P3-tagged content through.

**Scope:** J716s with the `m5pro-dcp` Hyprland profile (`~/.config/hypr/m5pro-dcp.lua`). Applies only while the
panel runs 10-bit (`appledrm.fw27_3_edr=Y`, the daily); at 8-bit nothing changes (Hyprland warns about wide colour
at 8-bit). The 10-bit daily already runs Hyprland's FP16 work buffer, so the only extra work is the gamut conversion
in the composite shader. **Status:** not yet looked at on the Mac (attended step in
`bench/requests/hdr-tt-ns-1.md`, part B).

## Install / undo

- `bash install.sh` as the desktop user: backs up `m5pro-dcp.lua` to `m5pro-dcp.lua.before-p3`, adds
  `cm = hdr and "dp3" or nil` to the panel's `hl.monitor` line, `hyprctl reload`.
- Check: `hyprctl monitors -j | grep colorManagementPreset` shows `"dp3"`; fullscreen HDR still switches
  (`render:cm_auto_hdr`) and returns to `dp3`.
- Undo: `bash install.sh --uninstall` (restores the backup, reloads).

Keep `render:non_shader_cm` at its default (`ignore`): other values let Hyprland put a gamut conversion into the
DRM CTM for fullscreen windows, i.e. into the DCP colour matrix that Night Light and True Tone also use.

## Upstream

The source of `m5pro-dcp.lua` is `contrib/pending/gpu/userspace/mesa-aurora/session-dcp/m5pro-dcp.lua`; once the
attended look passes, the same `cm` key goes there and this item becomes unnecessary.
