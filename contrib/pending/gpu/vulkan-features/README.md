# Vulkan feature work on the J716s (G17S), 2026-11-24

- `GAP-TABLE.md`: what the session exposes today vs Vulkan 1.4 and the optional features, with upstream PRs.
- `REQUEST.md`: attended validation plan (copy of /Volumes/m5pro/bench/requests/vulkan-features-1.md).
- `build-tree.sh`: builds any local aurora-silicon/mesa git ref (PR branches, merges) side by side in an Arch ARM container.
- `build-cts.sh`: builds deqp-vk (Vulkan CTS) for aarch64 in the same container.
- `probe/`: `vkfeat-probe`, headless mesh / ray query / RT pipeline / cooperative-matrix checks (GLSL in `shaders/`; compile with `glslangValidator --target-env vulkan1.3 -V`).

Test trees (sources: aurora-silicon/mesa aurora-wip 1c9fc72ce5f, 2026-11-24, which does not compile without PR #925):
- tip-soft-rt: tip + #925 + #332 (software RT, `ASAHI_M5_SOFT_RT=1`).
- tip-hwrq: tip + #925 + #337 + #873 (hardware ray queries, merge resolved by hand: native AS now default, query dispatch block re-homed in hk_cmd_dispatch.c, GS dead-query callback kept) + #456 (descriptor buffer on M5).
- hwrq-base1114: #337 + #873 as authored (base 6251a6e8188).
