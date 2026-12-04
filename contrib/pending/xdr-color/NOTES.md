# xdr-color: HDR/EDR, 10-bit/P3, True Tone and Night Shift on the J716s panel (phase 1, 2026-11-24)

Kernel patches: `patches/` (branch `j716s-xdrcolor` off the daily `j716s-ane2293` 0c6bb36ed14a). Userspace:
`contrib/omarchy-mac/true-tone/`. Attended test: `bench/requests/xdr-color-1.md`. Full evidence: `bench/xdr-color/NOTES.md`.

## What exists vs macOS

| Feature | State on the daily | Decision |
|---|---|---|
| HDR video / EDR | works (`cm_auto_hdr`, `appledrm.fw27_3_edr=1`) | none |
| EDR fade-down 2.0 s | the daily kernel already is the ramp commit (0c6bb36ed14a, builtin appledrm); never observed | `edr_headroom` read-out (patch 0002) + sampler in the test |
| 10-bit | XRGB2101010 framebuffer; DCP link colour ID 1 depth 8, exactly macOS's single ColorElement | none |
| P3 | appledrm tags RGB as P3-D65, EDID primaries P3-D65, Hyprland preset `srgb`: sRGB content oversaturated | `cm = "dp3"` in the panel's monitor rule (attended) |
| Night Shift | hyprsunset -> Hyprland CTM -> DRM CTM -> DCP location 9 matrix (A473 on 27.3) + brightness correction (A478); identity pair already sent after every mode set and accepted; not visually checked on 27.3; no schedule | attended check; schedule in `m5pro-colour` |
| True Tone | ALS reports room colour temperature (`in_colortemp_input`); no consumer; the one CTM belongs to hyprsunset/Omarchy | kernel composes a white point after the CTM (patch 0001), `m5pro-colour` sets it |

## Why the white point is composed in the kernel

macOS sends one location 9 matrix, the product of Night Shift and True Tone. On Linux the CTM is owned by hyprsunset (Omarchy's
indicator reads its temperature back), and a second CTM client would override it. GAMMA_LUT is desktop-26.x only. So the kernel takes
the product (white point x CTM) at the point where it converts the CTM for the firmware; an identity white point is bit-exact unchanged.

## Not verified

- That the 27.3 firmware applies the location 9 matrix at all (status 0 alone proved nothing on the M2), and whether in linear light.
- macOS's True Tone curve (not traced); defaults are a starting point.
- macOS 27.3 has never been traced with a display client on this Mac (no swap/set_matrix in the hv27 DCP trace).
