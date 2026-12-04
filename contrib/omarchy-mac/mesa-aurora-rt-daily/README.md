# mesa-aurora-rt-daily: daily session on the hardware ray tracing Mesa tree

Scope: `t6050` (M5 Pro / M5 Max: the native M5 acceleration structures and intersector need G17S/G17C).
Status: `prepared` 2026-11-25: tip-hwrq6 (`/opt/mesa-aurora-20261125-tip-hwrq6`, commit `fe6d47e4920d`) is installed side
by side on the Mac and verified (below); the switch to it is NOT applied. Running now: tip-hwrq4b plus the static TLS
workaround line (applied 2026-11-24, glmark2 7993, RT PASS; workaround added 2026-11-25 06:59).
Upstream target: `aurora-silicon/alarm-aurora` (`mesa-aurora` pin bump once #337, #873 and #456 are merged into aurora-wip
and the ray tracing gate is default-on); `aurora-silicon/mesa` (#337/#873 default-on; the eight fixes below as PRs).

## tip-hwrq6 (2026-11-25): what it fixes over tip-hwrq4b

Source: bench `vulkan-features/mesa-full`, branch `vk-hwrq6` = `vk-hwrq4` (tip-hwrq4b) + four commits; tarball
`bench/vulkan-features/out/mesa-aurora-20261125-tip-hwrq6.tar.zst` (sha256 `0a78be9e8c127b3f81e548a17c1ecf7289fae277684980f5241c40347a83c5a7`).

| Commit | Fixes |
|---|---|
| `8d985d052a9` agx: keep the other half of a partly overwritten source live | mesh shaders writing cull distances rendered nothing (`mesh_shader.ext.*cull_distance*`, 8), and 97 of 129 `clipping.*cull*`: the register cache gave a 32-bit read a last-use hint although the instruction wrote only its low half, and the M5 fragment prolog for two or more cull distances then lost its sample mask |
| `6661861e1c5` borealis: keep the committed procedural hit's attributes on M5 queries | `ray_tracing_pipeline.misc.hitattribute_closest_hit_correctness`: closest-hit saw the attributes of the last candidate instead of the committed one |
| `6e5fd59e340` agx: continue M5 ray queries past an empty batch that only looks complete | the 1.4 % of alpha-tested hits lost in dense scenes: after a continuation the intersector can return an empty batch that reads as complete while traversal is pending; the query now continues while ray packet word 15 advances (bounded) |
| `fe6d47e4920` asahi: keep the agx3 binder scratch vector out of TLS | EGL in Qt 6 and kitty (below): libgallium's static TLS block is 48 bytes again (1328 on tip-hwrq4b), so the `GLIBC_TUNABLES` workaround is gone |

Verification on the Mac (kernel 7.3.0-gccd8d4ac1ab1, results in `bench/vulkan-features/results/mesa-aurora-20261125-tip-hwrq6/`):
- gpubench rt.scene (medium, hardware RT) now equals software RT: 326091 (was 321487), 210641 at 64 instances (was
  210538), 290907 at 128 (was 289019), 326091 with `trace=pipeline` (was 321487); 16 instances and `alpha=0` unchanged.
- dEQP-VK (pass / fail): ray_query 22262 / 0, ray_tracing_pipeline.acceleration_structures 6638 / 0, rest of
  ray_tracing_pipeline 2380 / 0 (was 2379 / 1: hitattribute fixed), mesh_shader (all 28061) 1802 / 0 (the 8
  cull_distance cases pass), clipping (all 308) 308 / 0, binding_model.descriptor_buffer (all 5432) 4878 / 0,
  api (every 20th, 13376) 7627 / 0, pipeline (every 100th, 11723) 7923 / 2 + 1 QualityWarning (two
  `blend_operation_advanced` overlap cases; not yet re-run on tip-hwrq4b), synchronization (every 10th) finished, per-case
  count still on the Mac. No device loss, GPU recovery or Hyprland restart in any group.
- libgallium static TLS: 48 bytes (PT_TLS memsz 0x30; tip-hwrq4b 0x530). libvulkan_asahi uses TLS descriptors only.
- meson test --suite asahi: 178 / 0.
- Still to run on the Mac (it was parked by the owner on 2026-11-25 09:52 before these): synchronization2 (every 20th)
  and robustness (every 10th) samples, `tools/verify-tree.sh` (vulkaninfo, vkcube, vkfeat-probe rq/rtp, eglinfo,
  glmark2 full; target about 8025), `tools/egltest.sh` (qml6 with `QSG_RHI_BACKEND=opengl` and kitty without
  `GLIBC_TUNABLES`, tip-hwrq4b as the failing control), the rqprobe2 probe set, and the two pipeline failures on tip-hwrq4b.
  `tools/finish-hwrq6.sh` in the bench runs all of it in order under the Mac lock (finished CTS groups are skipped).

## What it changes

One file: `/etc/mesa-aurora/session.env`, which `/usr/local/bin/hypr-gpu-session` reads at login and exports to Hyprland,
the user manager and D-Bus activated apps. `session.env.rt-20261125-tip-hwrq6` points every Mesa path at
`/opt/mesa-aurora-20261125-tip-hwrq6` (installed side by side) and keeps the hardware ray tracing switches:

| Variable | Value | Why |
|---|---|---|
| `LD_LIBRARY_PATH`, `__EGL_VENDOR_LIBRARY_FILENAMES`, `LIBGL_DRIVERS_PATH`, `GBM_BACKENDS_PATH`, `VK_DRIVER_FILES`, `VK_ICD_FILENAMES` | `/opt/mesa-aurora-20261125-tip-hwrq6/...` | the new tree for GL, GLES, GBM and Vulkan |
| `__GLX_VENDOR_LIBRARY_NAME`, `ASAHI_M5_BRINGUP` | unchanged | as in the 11-17 file |
| `ASAHI_M5_NATIVE_AS` | `1` | native M5 acceleration structures (already the default in this tree) |
| `ASAHI_M5_RQ_INSTANCES`, `ASAHI_M5_RQ_CANDIDATE_API` | `1` | expose `VK_KHR_ray_query` on the hardware intersector |
| `ASAHI_M5_NATIVE_RT` | `1` | expose `VK_KHR_ray_tracing_pipeline` (+ maintenance1) |
| `GLIBC_TUNABLES` | removed | the TLS fix is in the tree; `apply.sh` also unsets it in the user manager |

History: the 2026-11-24 switch moved from `/opt/mesa-aurora-20261117` to tip-hwrq4b (hardware ray queries and RT pipelines,
754/1284 Mray/s coherent at depth 1/4, BLAS 22 Mtri/s, `VK_EXT_descriptor_buffer`, the M5 task payload stride fix #650;
then GL buffer shadowing under the threaded context, M5 bounding-box records widened for shared faces, no compiler hang for
ray queries in any-hit/intersection shaders, deeper RT recursion; patches in `bench/vulkan-features/patches/tip-hwrq4/`).
`session.env.rt-20261124-tip-hwrq3`, `session.env.rt-20261124-tip-hwrq4b` (now with the TLS workaround line, the live file)
and `session.env.rt-20261125-tip-hwrq5` are kept for reference; tip-hwrq5 (`6e5fd59e3406`, the three Vulkan fixes without
the TLS fix) was built but never installed on the Mac.

## Apply (owner, at the Mac)

```
scp -r contrib/omarchy-mac/mesa-aurora-rt-daily root@MACBOOK:/root/      # from the Studio
sudo bash /root/mesa-aurora-rt-daily/apply.sh                            # on the Mac, then log out and back in
```
`apply.sh` refuses unless `/opt/mesa-aurora-20261125-tip-hwrq6` is present with commit `fe6d47e4920d` and its libraries
resolve, and unless the current `session.env` is one of: the live tip-hwrq4b file with the TLS workaround (sha256
`cf25502b...`), the tip-hwrq4b file as installed 2026-11-24 (`db0cf6b9...`) or the 2026-11-17 native file (`755c992d...`).
It saves that file as `/etc/mesa-aurora/session.env.pre-tip-hwrq6`, installs the new one (plus a named copy
`/etc/mesa-aurora/session.env.rt-20261125-tip-hwrq6`), unsets in the user manager the variables the old file set and the
new one does not (`GLIBC_TUNABLES` from the live file), and restarts nothing. Tested on the Mac against a copy of
`/etc/mesa-aurora` (install, re-run, rollback, refusal of an unknown file, native file round trip).

Check after login: `sudo bash apply.sh --check` (Hyprland's environment shows the tip-hwrq6 `LD_LIBRARY_PATH`,
`ASAHI_M5_NATIVE_RT=1` and no `GLIBC_TUNABLES`), then as the desktop user `vulkaninfo --summary` (git-fe6d47e4920d),
`vkcube`, `glmark2-es2-wayland`, `vkfeat-probe rq` / `rtp` in `/home/rolo/vkfeat` (expect `PASS`), and a Qt OpenGL window
or kitty (EGL loads without the workaround).

## Roll back

```
sudo bash /root/mesa-aurora-rt-daily/apply.sh --rollback                 # then log out and in
```
This copies `session.env.pre-tip-hwrq6` back (the file that was live before) and unsets in the user manager the variables
the restored file does not set (the four `ASAHI_M5_*` switches when going back to the native file). By hand:
`cp /etc/mesa-aurora/session.env.pre-tip-hwrq6 /etc/mesa-aurora/session.env`, log out and in. No tree is removed.

## Known issues on tip-hwrq6

- `alpha=0` rt.scene: 341592 hardware vs 341591 soft, one hit, as on tip-hwrq4b (the opaque path, not the lost-hit bug).
- The empty-batch continuation (`6e5fd59e340`) recognises progress by ray packet word 15, measured but not documented
  hardware behaviour; it is bounded at 64 extra continuations per proceed step.
