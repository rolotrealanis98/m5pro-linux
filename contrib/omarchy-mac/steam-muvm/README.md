# steam-muvm: Valve's native arm64 Steam client inside a muvm microVM

- Scope: `J716s` / any 16 KiB-page Apple Silicon Linux. Status: **installed on the Mac (2026-11-25)**; the client updates itself and reaches its login
  window in the guest with software rendering; GPU in the guest is another agent's work (`bench/requests/gaming-vm-gpu-state.md`).
- Why muvm: `steamrtarm64/steam` has LOAD alignment 0x1000 and segfaults on the 16 KiB host (`omarchy-install-gaming-steam` leaves a Steam that cannot start).
  muvm (libkrun) runs the client in a 4 KiB-page guest (kernel 6.12.115 from libkrunfw) that shares the host root and `$HOME` over virtiofs, so
  `~/.local/share/Steam` is the same directory on both sides.
- Installed: package `steam` 1.0.0.87-1 + `steam-devices`, `gtk2`, `libibus`, `lsof` (Omarchy stable/alarm); `/usr/local/bin/m5pro-steam`;
  `~/.local/share/applications/steam.desktop` (overrides `/usr/share/applications/steam.desktop`, also the `steam://` handler);
  `~/.fex-emu/Config.json` (FEX RootFS path, see x86-fex).
- **The vulkan-driver trap:** the `steam` package depends on the virtual `vulkan-driver`; `omarchy-pkg-add` runs `pacman --noconfirm`, which picks the first
  provider, `nvidia-utils` (plus `egl-wayland`, `egl-gbm`, `egl-x11`): it would land NVIDIA EGL/Vulkan files on a Mac whose GPU stack is `/opt/mesa-aurora*`.
  Install with `pacman -S --needed --assume-installed vulkan-driver=1.4 steam` (what was done). Do not run `omarchy-install-gaming-steam` here.
  Pin: the `steam` package comes from the `omarchy` repo; hold it with `IgnorePkg = steam` only if a stable update must be reviewed first.
- Guest RAM: `--mem=24576` (24 GiB of 44 GiB) by default, `M5PRO_STEAM_MEM_MIB` overrides. muvm's own default is 80 % of RAM (36.8 GiB); it is given on demand
  and returned through the balloon, but 24 GiB leaves the host 20 GiB for the compositor, the GPU heap (host Vulkan heap is 22.5 GiB) and page cache.
  `--vram` reported to games: 16384 MiB (`M5PRO_STEAM_VRAM_MIB`). CPUs: muvm's default (the 6 performance cores 12-17); `M5PRO_STEAM_MUVM_ARGS="-c 0-17"` for all.
- Session Mesa variables are removed for the guest (the host `/opt` Mesa cannot reach the GPU through virtio-gpu yet); `M5PRO_STEAM_KEEP_GPU_ENV=1` keeps them.
- Install: `sudo contrib/omarchy-mac/install-item.sh --user rolo steam-muvm` after `sudo pacman -S --needed --assume-installed vulkan-driver=1.4 steam`.
- Undo: `sudo contrib/omarchy-mac/install-item.sh --user rolo --remove steam-muvm; sudo pacman -R steam steam-devices`; `rm -r ~/.local/share/Steam ~/.steam`.
- Debug: `RUST_LOG=error m5pro-steam` prints the guest's output (it arrives as `init_or_kernel` log lines).
- Upstream target: omacom/omarchy-pkgs `steam` (aarch64): depend on a real provider or drop `vulkan-driver`, and ship the muvm launcher for 16 KiB hosts.
