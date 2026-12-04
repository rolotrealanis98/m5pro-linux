# audio-pkgs

Packaging side of `desktop.audio-ui`: the J716 userspace as a package, and bankstown. The speaker path (speakerguardd v2, `sgv2.*` chain, speakersafetyd conf, `99-asahi-j716.conf`) is the speaker agent's and is not in here.

**Findings (2026-11-24, Omarchy repo databases read):**
- Omarchy **edge** already ships `bankstown 1.1.0-3` (aarch64, signed). Stable does not. So nothing needs packaging: `install.sh` installs the edge package pinned by sha256 and signature. It only adds `/usr/lib/lv2/bankstown.lv2/`. No active graph names it (the speaker path is speakerguardd v2; only `graph-bankstown.json` would), so it changes no sound today. Asahi's own PKGBUILD builds it with cargo (Rust, MIT).
- `aurora-audio 4.1.aurora3-6` (edge; stable -3) carries `j316`, `j616`, `j700` graphs and `alsa-ucm-conf-aurora 10.aurora3-2` carries J316/J616/J700 UCM: **no J716**. `triforce-lv2 0.3.2` is installed here; `lsp-plugins-lv2` too.
- The J716 files on the Mac are all unowned by pacman. The non-speaker ones are byte-identical to the repo (checked by sha256: `MacBook Pro J716.conf`, `j716/HiFi.conf`, `j716/Headphones.conf`, `99-asahi-j716-jack.conf`, `99-asahi-j716-bluetooth.conf`).
- `pkg/PKGBUILD` (`aurora-audio-j716`) packages exactly those five files, depending on `alsa-ucm-conf-aurora` and `wireplumber`. It is the shape an upstream offer to aurora-silicon/alsa-ucm-conf-asahi and asahi-audio would take (UCM into the UCM repo, fragments into aurora-audio). Not built yet: `build.sh` builds it without root and `build.sh --compare` lists "same / DIFFERS" against the installed files. Installing it would need `pacman -U --overwrite` for the five paths (identical bytes); not part of the request.
- `alsa-ucm-conf-asahi 10-1` is what is installed (`IgnorePkg` has both names); switching to `alsa-ucm-conf-aurora` is a package swap that conflicts with it and is not proposed here.

| | |
|---|---|
| Scope | t6050 (J716s files) / generic (bankstown) |
| Installed | bankstown only: `/usr/lib/lv2/bankstown.lv2/*` via `sudo bash install.sh` (nothing for the package build) |
| Install | `sudo bash contrib/omarchy-mac/audio-pkgs/install.sh`; build the package with `bash contrib/omarchy-mac/audio-pkgs/build.sh --compare` (work dir `~/m5pro-audio-pkgs`) |
| Undo | `sudo bash install.sh --remove`; `rm -r ~/m5pro-audio-pkgs` |
| Upstream | aurora-silicon/alsa-ucm-conf-asahi (J716 UCM), aurora-silicon/asahi-audio (jack/Bluetooth fragments; the J716 graph after the speaker agent's decision) |
