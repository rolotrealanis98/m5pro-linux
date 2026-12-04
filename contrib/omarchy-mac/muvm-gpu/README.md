# muvm-gpu: the Apple GPU inside muvm (Steam, FEX, Proton)

Scope: `t6050` as tested (any Mac on the aurora DRM driver: M3 and later, since the change is the driver name).
Status: `installed` 2026-11-25 (side by side, nothing in `/usr` replaced). Verified in the guest: Vulkan, GL, x86 Vulkan/GL under FEX,
DXVK through x86 Wine, and the arm64 Steam client (sign-in window rendered, Steam's GpuTopology reports "Apple M5 Pro (G17S B1)", driver
26.2.99). Not verified yet: a real game through Proton, and the x86 native-context build (`M5PRO_MUVM_X86=native`), see Next.
Upstream target: `virglrenderer` (freedesktop, the two patches below), `AsahiLinux/muvm` (the `drm+venus` mode); Omarchy/alarm-aurora
for packaging (a `virglrenderer` and `muvm` with these patches would make the wrapper's `/opt` paths unnecessary).

## Path chosen: the asahi DRM native context, plus Venus for x86

The J716s kernel GPU driver is the asahi driver renamed to `aurora`. Its uAPI keeps the asahi ioctl numbers, and every structure the
asahi native context forwards (`get_params`, `gem_create`, `vm_bind`, `gem_bind_object`, `submit`, `sync`, `vm_create`, `get_time`) is
byte-identical to upstream; `queue_create` and the render/compute commands only grew at the tail (the DRM core zero-extends, and the
command buffer carries no host pointers). Borealis (the host Mesa) already has the guest side (`agx_device_virtio.c`, `is_virtio` guards).
So the native context needed two host-side fixes in virglrenderer, no protocol work and no guest Mesa change:

1. `drm: serve the aurora kernel driver with the asahi native context`: virglrenderer opened only a render node named `asahi`, so muvm's
   guest had no DRM capset at all (guest GL fell to softpipe, Vulkan found no device).
2. `drm/asahi: refuse unsupported queue priorities as an ioctl error`: the asahi Gallium driver asks for a HIGH priority queue and falls
   back to MEDIUM when that fails; virglrenderer failed the whole ccmd dispatch instead, the context stopped, and every guest EGL/GLX
   program hung in `vdrm_host_sync()`.

Venus (guest Mesa `vulkan-virtio`, host Borealis through virglrenderer's render server) also works on this host driver (it has
external memory fd/dma-buf, DRM format modifiers, queue_family_foreign, timeline semaphores, sync fd), but it is a second Vulkan driver
in the middle: it is used here only for x86 processes. FEX's Ubuntu 24.04 RootFS ships a stock x86 Venus ICD (kisak Mesa 26.1.6) but no
M5-capable asahi driver, so x86 games get Venus without building anything. muvm can only pick one GPU mode, so muvm gets a third mode,
`drm+venus`, which initializes both (virglrenderer supports that; it is one flag set).

GL defaults to zink in the guest (on the native context for aarch64, on Venus for x86): the RootFS's upstream x86 asahi GL driver
claims the M5 over the native context although it cannot drive it, and an environment variable cannot differ per architecture
(FEX's `FEX_ENV` appends, it does not override). `M5PRO_MUVM_GL=asahi` gives aarch64 processes native asahi GL.

## Measured (2026-11-25, guest kernel 6.12.115 4 KiB, muvm 6 vCPUs)

Host kernel 7.3.0-ga41b3fe3946c (the 1080p host GLES numbers: 7.3.0-g6b87def36ce2), Borealis tip-hwrq4b (`3a3667fe62`).

| Test | Host | Guest native ctx (aarch64) | Guest Venus |
|---|---|---|---|
| vulkaninfo device | Apple M5 Pro (G17S B1), Borealis | same, Borealis 26.2.99 over virtio | Virtio-GPU Venus (Apple M5 Pro (G17S B1)), Vulkan 1.4.334 |
| Same pixel shader, GLES offscreen 3408x2112, iter 64 / 256 | 177.3 / 45.6 fps | 176.4 / 45.6 (zink), 174.3 / 45.4 (asahi GL) | |
| Same shader, 1920x1080, iter 64 / 256 | 584.8 / 154.5 (GLES) | | x86 DXVK 3.1.1: 410.6 / 128.5; x86 wined3d (zink): 427.2 / 134.5 |
| glmark2 4K offscreen (terrain, refract, phong) | 963 (311 / 347 / 2235) | 941 asahi GL (310 / 345 / 2171), 1159 zink | |
| glmark2 800x600 (5 scenes) | 3469 | | 2965 (zink on Venus) |
| vkmark headless 800x600 (5 scenes) | 9922 | 5008 | 4957 |
| vkcube 600 frames, X11 through muvm's bridge | vsync 60 | 107 fps | 108 fps; x86 vkcube 105 fps |
| x86 glxgears (zink on Venus) | | | 120 fps (vsync) |

Reading: GPU-bound work runs at host speed over the native context (99-100 %). Tiny scenes (vkmark at 5000+ fps) are bound by a
0.1-0.2 ms per-frame round trip through virtio, not by the GPU. x86 D3D11 through DXVK on Venus reaches 70-83 % of the host.

## Installed on the Mac

| Path | What |
|---|---|
| `/usr/local/bin/m5pro-muvm-gpu` | wrapper (this folder): sets the host and guest environment and starts the patched muvm |
| `/opt/virglrenderer-aurora-20261125b/` | virglrenderer 1.3.0 + 2 patches (`f43d0850`), with its own `libexec/virgl_render_server` |
| `/opt/virglrenderer-aurora-20261125/` | first build (patch 1 only, `fff9a631`), superseded, kept |
| `/opt/muvm-gpu-20261125/` | muvm 0.7.0 + `drm+venus` mode (`9dd8ab67`): `bin/muvm`, `bin/muvm-guest` |
| `/opt/venus-guest-20261125/` | aarch64 Venus ICD extracted from Arch `vulkan-virtio 1:26.3.1-3` (+ `vulkan-mesa-implicit-layers`), not installed through pacman; `virtio_icd.aarch64.json` points at it |
| `/opt/mesa-aurora-x86_64-20261125-tip-hwrq4b/` | x86_64 Borealis Vulkan (same source as the session tree, `3a3667fe62cc`), built in an amd64 Ubuntu 24.04 container against the FEX RootFS's library versions (`tools/build-mesa-x86.sh`); used only with `M5PRO_MUVM_X86=native`. Installed, NOT yet run (the Mac was parked) |
| `/opt/dxvk-test-20261125/` | test kit only: wine-proton 11.0-3 amd64 wow64 (Kron4ek), DXVK 3.1.1, `d3d11bench.exe` (source `tools/d3d11bench.cpp`), Wine prefix |
| `/var/tmp/venus-test/` | test scripts and results (throwaway) |

The system `muvm`, `libkrun`, `virglrenderer` and Mesa packages are untouched; `/etc/mesa-aurora/session.env` is only read (the wrapper
follows whatever Mesa tree the session uses).

## Use

```
m5pro-muvm-gpu [muvm options] -- CMD      # e.g. m5pro-muvm-gpu --mem=24576 --vram=16384 -- steam
M5PRO_MUVM_GPU_MODE=drm|venus|software    # default drm+venus
M5PRO_MUVM_GL=asahi                       # native asahi GL for aarch64 processes (default zink)
M5PRO_MUVM_X86=native                     # x86 Vulkan over the native context (x86_64 Borealis) instead of Venus; untested
```
muvm runs one VM per user (`$XDG_RUNTIME_DIR/muvm.lock`): a command only gets the GPU when the VM was started by this wrapper; a later
`muvm`/`m5pro-muvm-gpu` call attaches to whatever VM is running. For a second, separate VM (tests), give it its own runtime dir:
`XDG_RUNTIME_DIR=/run/user/1001/m5gpu-test m5pro-muvm-gpu ...`.

The session-restore item snapshots X windows of muvm guests too and relaunches the whole muvm command after a reboot; close test windows
before a reboot or kill the relaunched VM.

## Install / undo

Build (Studio, Arch Linux ARM container `gaming-vm-build`, through `kbuild-slot`):
```
cd /Volumes/m5pro/bench/gaming-vm-gpu
REF=aurora-native-context TAG=aurora-20261125b /Volumes/m5pro/bench/kbuild-slot tools/build-virgl.sh
REF=gpu-drm-venus TAG=gpu-20261125 /Volumes/m5pro/bench/kbuild-slot tools/build-muvm.sh
```
Sources: `/Volumes/m5pro/bench/gaming-vm-gpu/src/{virglrenderer,muvm}` (branches above; the patches are also in `patches/`).
Install (Mac, root): unpack `out/virglrenderer-aurora-20261125b.tar.zst` and `out/muvm-gpu-20261125.tar.zst` into `/opt`;
`pacman -Sw --cachedir /opt/venus-guest-20261125/pkg vulkan-virtio`, `bsdtar -xf` the two packages' `usr/` into `/opt/venus-guest-20261125`
and write `virtio_icd.aarch64.json` with the absolute `library_path`; `install -m755 m5pro-muvm-gpu /usr/local/bin/`.
Undo: `rm /usr/local/bin/m5pro-muvm-gpu; rm -r /opt/virglrenderer-aurora-20261125 /opt/virglrenderer-aurora-20261125b /opt/muvm-gpu-20261125 /opt/venus-guest-20261125 /opt/mesa-aurora-x86_64-20261125-tip-hwrq4b /opt/dxvk-test-20261125`.

## Next

- Test `M5PRO_MUVM_X86=native` (x86 DXVK over the native context instead of Venus; the remaining 17-30 %):
  `XDG_RUNTIME_DIR=/run/user/1001/m5gpu-test M5PRO_MUVM_X86=native m5pro-muvm-gpu -i --mem=12288 -- /var/tmp/venus-test/guest-x86n.sh n1`
  (results in `/var/tmp/venus-test/x86n-n1.txt`: x86 vulkaninfo must say "Apple M5 Pro (G17S B1)" / Borealis; compare the DXVK lines with
  410.6 / 128.5 fps on Venus). If it holds, make `native` the default. 32-bit Vulkan is not needed for Proton's wow64 mode; a classic
  (non-wow64) Wine would need an i386 build too.
- A real game through Steam/Proton with the GPU: start Steam with `m5pro-muvm-gpu` (or switch `m5pro-steam` to it, see the gaming state
  file), then measure against the same game natively where one exists.
- FEX thunks would forward x86 Vulkan/GL to the aarch64 Borealis without an x86 build, but `fex-emu 2604-2` ships no thunk libraries.
- Upstream: send the two virglrenderer patches and the muvm mode.
