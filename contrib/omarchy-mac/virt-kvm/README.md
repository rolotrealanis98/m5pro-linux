# virt-kvm

One QEMU guest under KVM, with a report (`virt.kvm`).

**Host state (2026-11-24, read-only):** `/dev/kvm` is 0666; boot log has `kvm [1]: IPA Size Limit: 42 bits`, `nv: 571 coarse / 710 fine grained trap handlers`, `Non-architectural vgic, tainting kernel`, `GICv3: no GICV resource entry`, `disabling GICv2 emulation`, `GICv3 sysreg trapping enabled`; command line has `kvm-arm.wfi_trap_policy=trap` and `arm64.nowfxt`. Page size 16384; 44 GB RAM. `qemu-system-aarch64 11.1.3` is in `extra` (not installed; only `qemu-user-static`), `crosvm` and `muvm` are not in any repo (muvm is in Omarchy edge: see `x86-fex`). The kernel has virtio blk/net/console/pci/mmio built in and no vhost-net or vsock.

**What the script does:** `--prep` downloads (not installs) Arch Linux ARM's `linux-aarch64` kernel (4 KiB pages: the "4 K guest on a 16 K host" case) and busybox to `~/m5pro-kvm/` and builds an initramfs; `--run` boots it with `qemu-system-aarch64 -M virt,gic-version=3,its=off -accel kvm -cpu host -smp 2 -m 512`, 90 s limit. The guest prints kernel, CPU count, memory, sleeps 2 s (timer check) and powers off. The report shows guest output, host dmesg lines produced during the run (vgic, stage-2, EL2) and PASS/FAIL. `--accel tcg` is the control run.

**Unverified:** that the guest kernel image name inside the package is `boot/Image` (the script falls back to the first `boot/Image*` or `vmlinuz*`), that `its=off` is what this vGIC wants, and whether a 4 KiB guest boots on this 16 KiB host with `-cpu host`.

| | |
|---|---|
| Scope | t6050 (any 16 K-page Apple Silicon host) |
| Installed | `/usr/local/bin/m5pro-kvm-smoke`; working files `~/m5pro-kvm/` |
| Install | `sudo contrib/omarchy-mac/install-item.sh virt-kvm`, then `sudo pacman -S --needed qemu-system-aarch64` |
| Undo | `rm -r ~/m5pro-kvm`; `sudo pacman -R qemu-system-aarch64` (and its orphan deps); `sudo contrib/omarchy-mac/install-item.sh --remove virt-kvm` |
| Upstream | aurora-silicon/linux report if the guest hangs (vGIC / WFxT, #1724) |
