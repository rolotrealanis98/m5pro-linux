# vulkan-features-1: attended validation of Vulkan features on the J716s (prepared 2026-11-24)

Status: nothing below has been run on the MacBook. Prepared by the vulkan-features agent. Needs the owner at the Mac (GPU-heavy; a GPU fault can still take the compositor down).
Background: /Volumes/m5pro/bench/vulkan-features/GAP-TABLE.md (gap table), README in contrib/pending/gpu/vulkan-features/.

## What is staged (all on /Volumes/m5pro/bench/vulkan-features/out, sha256 next to each)
| File | What |
|---|---|
| mesa-aurora-20261124-tip-soft-rt2.tar.zst | aurora-wip 1c9fc72 + #925 (build fix) + #332 (software RT) + one local commit (7b88f08f4c0) that makes #332 reachable on the tip (in #332 as posted, the native-AS-by-default branch hides the software branch on every M5). Without env it equals tip (control for the 11-17 tree); `ASAHI_M5_SOFT_RT=1` turns on ray query, RT pipeline, maintenance1. sha256 958032045728ccac5775e5c72f7060076c07bbbbf1f614e16a8441f4b41c084f. Prefix /opt/mesa-aurora-20261124-tip-soft-rt2. (mesa-aurora-20261124-tip-soft-rt2.tar.zst is the first build without that commit: ray tracing cannot be enabled in it; do not install it) |
| mesa-aurora-20261124-tip-hwrq3.tar.zst | tip + #925 + #337 + #873 (hardware ray queries) hand-rebased + #456 (descriptor buffer on M5), source commit 6b7e0de37249 in mesa-hwrq-port. Compiles; `meson test --suite asahi` 178/178 (includes hk_m5_rt_runtime); the rebase needed API ports (binder mnemonic enum) and a test stub (epilogue decoder gone from the tip). sha256 5bd521a709453ea75d3e9332afe02d72403fa4e44e07524e6292a640fe2f4a6b. Prefix /opt/mesa-aurora-20261124-tip-hwrq3. Untested on hardware |
| mesa-aurora-20261124-hwrq-base1114.tar.zst (sha256 d599ac990ed3c5947b05063932cd8d8b18c605fd3b41a0e683cce007d6392c96) | #337 + #873 exactly as the author built them (base 11-14, no newer fixes). Fallback if the rebased tree misbehaves; separates "rebase error" from "RT bug" |
| vkfeat-probe-20261124.tar.zst | `vkfeat-probe` + SPIR-V: headless pass/fail for mesh+task, mesh-only, ray query, RT pipeline, cooperative matrix. Passed mesh, mesh-only, ray query and RT pipeline on lavapipe in the container; the cooperative-matrix test could not be run there |
| vulkan-cts-1.4.7.1-aarch64.tar.zst | deqp-vk from VK-GL-CTS tag vulkan-cts-1.4.7.1 (release build, 94 MB binary + `vulkan/` and `amber/` data dirs; extract and run from inside `vulkan-cts/`). Smoke-tested on lavapipe in the container (`dEQP-VK.api.smoke.triangle` passes with `--deqp-surface-type=fbo`) |
Each tree is a full Mesa (GL + Vulkan) prefix; none touches /usr, pacman, session.env or Hyprland. `holds.conf` / IgnorePkg are not involved (files only under /opt and /home/rolo/vkfeat). The 11-17 session tree stays the baseline.

## Step 0: preflight (read-only, no owner needed)
`mbp 'uptime; dmesg | tail -5; df -h /opt /home | tail -2; ls /opt'` expected: no GPU errors, 1 GB free. Confirm the session tree: `readlink /proc/$(pgrep -x Hyprland)/environ` is not needed; `tr "\0" "\n" </proc/$(pgrep -x Hyprland)/environ | grep LD_LIBRARY` shows /opt/mesa-aurora-20261117/lib.

## Step 1: install side by side (reversible)
From the Studio, per tarball (`contrib/omarchy-mac/mesa-aurora-side-by-side/install-tree.sh` checks sha256, refuses to overwrite, verifies libs resolve):
```
install-tree.sh root@MACBOOK /Volumes/m5pro/bench/vulkan-features/out/mesa-aurora-20261124-tip-soft-rt2.tar.zst
install-tree.sh root@MACBOOK .../mesa-aurora-20261124-tip-hwrq3.tar.zst
install-tree.sh root@MACBOOK .../mesa-aurora-20261124-hwrq-base1114.tar.zst   # only if step 3 needs it
```
(install-tree.sh looks for SHA256SUMS next to the tarball; use `shasum -a 256 -c <name>.sha256` first instead.) Probe: `scp vkfeat-probe-20261124.tar.zst root@MACBOOK:/root/ && mbp 'mkdir -p /home/rolo/vkfeat && tar --zstd -C /home/rolo/vkfeat -xf /root/vkfeat-probe-20261124.tar.zst && chown -R rolo /home/rolo/vkfeat'`.
Expected: `ok` lines for libgallium, libvulkan_asahi, ICD json, "libraries resolve". Rollback: `rm -rf /opt/mesa-aurora-20261124-* /home/rolo/vkfeat /root/*.tar.zst`.

## Step 2: baseline and feature listing (user rolo, any session; light GPU)
Define per tree `E=/opt/mesa-aurora-20261124-<name>`; every run uses
`env LD_LIBRARY_PATH=$E/lib VK_DRIVER_FILES=$E/share/vulkan/icd.d/asahi_icd.aarch64.json ASAHI_M5_BRINGUP=1 ...` (the session's own variables; the 11-17 notes say the default admission works without the bring-up variable, run once each way on the tip control).
1. Control: `vkfeat-probe` against /opt/mesa-aurora-20261117 and then tip-soft-rt2 without `ASAHI_M5_SOFT_RT`. Expected: `PASS mesh-only`, `PASS mesh+task`, `SKIP ray_query` (extension not exposed), `SKIP ray_tracing_pipeline`, cooperative_matrix PASS or FAIL (first hardware run, report whichever). `vulkaninfo --summary` shows Mesa 26.3.0-devel with git 1c9fc72/db928e7.
2. Soft RT: `ASAHI_M5_SOFT_RT=1` on tip-soft-rt2, `vkfeat-probe rq` then `rtp`. Expected PASS both (3 hits t=2 prim 0, 1 miss); `vulkaninfo | grep -E "KHR_ray|acceleration"` lists ray_query, ray_tracing_pipeline, ray_tracing_maintenance1.
3. Hardware RT: tip-hwrq3 with `ASAHI_M5_NATIVE_AS=1 ASAHI_M5_RQ_INSTANCES=1 ASAHI_M5_RQ_CANDIDATE_API=1` (ray query) and additionally `ASAHI_M5_NATIVE_RT=1` (pipelines; the rebased tree makes NATIVE_AS the default, the variable is harmless). `vkfeat-probe rq` then `rtp`. Expected PASS; if the rebased tree fails or faults, repeat with hwrq-base1114. Abort at the first `dmesg` GPU fault/timeout line and report it (do not retry in a loop).
4. Descriptor buffer: `vulkaninfo | grep descriptor_buffer` on tip-hwrq3 expected present (#456).
After each run: `dmesg | tail` for fault/timeout/recover/"submit failed" lines (expected none).

## Step 3: gpubench RT numbers (only after step 2 passes on that tree)
`/opt/gpubench/bin/gpubench-rt-vk` with the same env; rt.rays (coherent/incoherent, depth 1/4/16), rt.scene, rt.asbuild. Reference from the #337 author on a J714s: rt.rays medium coherent 744 Mray/s at depth 1, 1232 at depth 4; rt.asbuild BLAS 21.5 Mtri/s. Record, compare soft vs hardware.

## Step 4: dEQP-VK subsets (deqp-vk, run on the MacBook from /home/rolo/vkcts/vulkan-cts (extract the tarball to /home/rolo/vkcts; scp as for the probe); each group in its own process with `--deqp-log-images=disable --deqp-surface-type=fbo --deqp-visibility=hidden`, 10 min timeout, dmesg check between groups)
Order (small first, stop at the first GPU fault):
1. `dEQP-VK.api.smoke.*`, `dEQP-VK.info.*`, `dEQP-VK.api.driver_properties.*`
2. `dEQP-VK.mesh_shader.ext.*` (control tree; expect most pass; G17S known: multiview capped at 16 views)
3. `dEQP-VK.compute.cooperative_matrix.*`
4. `dEQP-VK.ray_query.*` and `dEQP-VK.ray_tracing_pipeline.*` on the soft and hardware trees (author results on J714s for soft: 0 fail; 22,262 and 9,042 pass), in slices of at most 5,000 cases
5. `dEQP-VK.binding_model.descriptor_buffer.*` on tip-hwrq3
Record pass/fail/NotSupported per group in /Volumes/m5pro/bench/vulkan-features/results/<tree>/. Unverified: the CTS binary has run only on lavapipe, not on this GPU.

## Step 5: native GL vs zink A/B (user rolo; session is already native)
Per tree and for the 11-17 baseline: `glmark2-es2-wayland` (11-scene subset as in gpu-mesa-aurora-1: 800x600, 5 s) with `__EGL_VENDOR_LIBRARY_FILENAMES=$E/share/glvnd/egl_vendor.d/50_aurora.json LIBGL_DRIVERS_PATH=$E/lib/dri` (native) and the same plus `MESA_LOADER_DRIVER_OVERRIDE=zink` (zink), 3 rounds, medians; `vkmark` for the Vulkan side; `scripts run-ab.sh` / `app-check.sh` in /home/rolo/gpu-ab already do this. Expected: native about 3400 vs zink about 1850 (11-17); new tree within noise of 11-17 on G17S Vulkan. Check windows render correctly (Alacritty text, glmark2 horse scene).

## Rollback
`rm -rf /opt/mesa-aurora-20261124-tip-soft-rt2 /opt/mesa-aurora-20261124-tip-hwrq3 /opt/mesa-aurora-20261124-hwrq-base1114 /home/rolo/vkfeat /home/rolo/vkcts`. Nothing global changed; the session keeps running /opt/mesa-aurora-20261117 throughout.

## Not in this request
Switching the session to a new tree, packaging (PKGBUILD), anything on the kernel side (soft faults #2081 is the power10 agent's; Mesa side needed there: strict sparse residency is already keyed on `agx_has_soft_fault`, so nothing to build, only a CTS `sparse_resources` run once the bit exists).

## Upstream state at preparation
base aurora-wip 1c9fc72ce5f (2026-11-24 05:53 EST). Already in it: #427, #894, #895, #689, #899, #900, #901 and the M5 fixes #665/#650/#690/#616/#552/#579/#576/#765. #925 (build fix) merged upstream afterwards (tip 4af141fe167); the test trees carry it as a local commit. Rebasing the trees onto 4af141fe167 was not needed for the PRs listed.
