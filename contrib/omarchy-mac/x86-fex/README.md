# x86-fex

Install plan and checker for `virt.x86`: FEX-Emu, muvm and Steam through `omarchy-steam-fex`.

**Findings (2026-11-24):**
- `omarchy-steam-fex 1.0.0-4` (stable) depends on `steam`, `muvm` and `FEX-Emu`; **`muvm` and `FEX-Emu` are not in stable**, so `pacman -S omarchy-steam-fex` fails today. Edge has `fex-emu 2604-2` (provides `FEX-Emu=2604`, replaces `FEX-Emu`) and `muvm 0.7.0-2`, both signed; `steam 1.0.0.87-2` is also on edge (stable has -1). Also in Omarchy's repos: `box64 0.4.5.1` (stable and edge), an alternative x86-64 emulator without muvm; not part of this plan.
- Arch repos have what they need: `libkrun 1.19.8` (needs `libkrunfw 5.6.4`, `virglrenderer`), `passt`, `socat`, `squashfuse`, `squashfs-tools`, `erofs-utils`, `xxhash`.
- `steam` also needs a `vulkan-driver` provider; none is installed (Mesa 26.3.1 here does not provide it). The plan uses `--assume-installed vulkan-driver` so the Aurora GPU stack, which is another agent's, is not touched. Whether Steam games get 3D in the muvm guest is **unverified**: muvm's GPU path is virtio-gpu (virglrenderer / native context), and an Aurora-GPU native context does not exist as far as the repo shows. Expect CPU rendering or no 3D until proven.
- Today x86-64 programs run through `qemu-user-static` binfmt (x86_64, i386, i486) and Docker amd64. FEX's package registers `FEX-x86` / `FEX-x86_64` binfmt handlers at boot via `binfmt.d`; with the qemu ones also present, the kernel uses the most recently registered match, so which one answers native x86 ELF files after install is to be read from `m5pro-x86-check`. Undo is removing the packages.
- The host page size is 16384; FEX and Steam want 4096. That is the reason for muvm (a 4 KiB guest kernel).

| | |
|---|---|
| Scope | t6050 / any 16 K-page Apple Silicon Mac |
| Installed | `/usr/local/bin/m5pro-x86-check`; packages `fex-emu`, `muvm` (+ `libkrun libkrunfw passt socat squashfuse squashfs-tools erofs-utils xxhash virglrenderer`), later `steam`, `omarchy-steam-fex`; `~/.fex-emu/` (rootfs, per user) |
| Install | `sudo contrib/omarchy-mac/install-item.sh x86-fex`; `sudo bash contrib/omarchy-mac/x86-fex/install.sh --check`, then `... fex`, then `... steam` |
| Undo | `sudo bash contrib/omarchy-mac/x86-fex/install.sh --remove`; `rm -r ~/.fex-emu ~/.local/share/Steam`; `sudo contrib/omarchy-mac/install-item.sh --remove x86-fex` |
| Upstream | omacom/omarchy-pkgs: promote `fex-emu` and `muvm` from edge to stable so `omarchy-steam-fex` installs (same as the power-profiles case) |

**Measured 2026-11-25 (J716s, kernel 7.3.0-gccd8d4ac1ab1):**
- Installed with `install.sh fex` (fex-emu 2604-2, muvm 0.7.0-2, libkrun 1.19.8, libkrunfw 5.6.4, virglrenderer 1.3.0, passt). RootFS: `FEXRootFSFetcher -y -x --distro-name=ubuntu --distro-version=24.04` as the user
  (2.4 GB in `~/.local/share/fex-emu/RootFS/Ubuntu_24_04`); `~/.fex-emu/Config.json` = `{"Config": {"RootFS": "/home/rolo/.local/share/fex-emu/RootFS/Ubuntu_24_04"}}` (the bare name is not found inside the guest).
- FEX on the 16 KiB host: does not start (`<jemalloc>: Unsupported system page size`, abort). Inside muvm (`muvm -- FEXBash -c ...`): works, guest page size 4096.
- AVX: the x86 guest sees `fma sse4_2 aes avx f16c avx2 bmi2 sha_ni vaes` (no avx512).
- Hardware TSO: **no**. Host boot log: `CPU features: CPU advertises Apple TSO but it is broken, ignoring`; `prctl(PR_SET_MEM_MODEL, PR_SET_MEM_MODEL_TSO)` returns EINVAL
  on the host and in the guest (libkrunfw 6.12.115 has no memory-model control; `gaming-bench/tso-probe.c`). FEX therefore uses its software TSO (half-barrier/LRCPC
  atomics, `TSOEnabled` default on); per-game `"TSOEnabled": "0"` is faster and unsafe for multithreaded games.
  Cause (measured 2026-11-25, probe module `/Volumes/m5pro/bench/tso-1/probe/`): Linux runs at EL2 (VHE, HCR_EL2 0x488000038, nothing below it), and on all 18 CPUs
  ACTLR_EL2 and ACTLR_EL12 read 0xc00 and ignore every write: TSO (bit 1), APFLG (bit 4) and every other bit macOS writes (0, 3, 5, 6, 9-14), including bits 10-11,
  which macOS's T6050 kernel clears on each CPU at boot. Neither stage 1 nor aura writes ACTLR, so the register is locked before they run on this raw boot object path.
  macOS on T6050 still switches ACTLR bits 1 and 4 per Rosetta thread, and an M4 Pro (J616s) booted from a Mach-O `kcbz 0` stage 1 has working TSO (aura
  `docs/macho-boot-object.md`). No kernel change can fix it here; the next test is the probe on a Mach-O stage 1 (aura #274). KVM guests are locked out too (ACTLR_EL12).
- GPU in the guest: software only so far, see `bench/requests/gaming-vm-gpu-state.md`. Steam: `contrib/omarchy-mac/steam-muvm/`.
- muvm is single-instance per user (`/run/user/1001/muvm.lock`): a second `muvm ...` joins the running VM, so two agents or a probe and Steam collide. muvm's X11 bridge needs
  `DISPLAY=:0` set on the host (the guest then gets `DISPLAY=:1`); Hyprland's session env has no DISPLAY.
