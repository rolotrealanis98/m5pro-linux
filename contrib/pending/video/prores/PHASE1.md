# ProRes (APR) on the J716s, phase 1 (2026-11-24)

Studio-side work: code read, branch built, offline tests run. Nothing installed on or written to the MacBook; the
hardware steps are in `/Volumes/m5pro/bench/requests/prores-t6050-1.md`. Supersedes the "stop after observing"
recommendation of `FEASIBILITY.md` (2026-11-08): upstream has since done the T6050 work that study expected to take weeks.

## What the T6050 init table is, and where it comes from

- **It is not firmware and not per machine.** APR is a firmware-less MMIO descriptor-ring engine. Before the first job
  the driver writes four register tables: SCODEC system (`aux`, 82 rows), SCODEC control (`ctrl`, 12), engine core (80)
  and the AXI-to-fabric wrapper (62), then its own ring, statistics, quantiser and DC-scale setup.
- **Source:** an MMIO trace of macOS 27.0 (`AppleProResHW`) on a J714s (14-inch M5 Pro, same T6050 die), merged upstream
  as built-in rows: aurora-silicon/linux #2055 (`76af35c0b826`, DjDeveloperr, 2026-11-15/17). Validation there: probe
  `ProRes encoder, id 0x40018`, Proxy/LT/422/HQ at 1080p and 422 at 720p, byte-identical across 10 jobs, independent
  libavcodec decode at 48-65 dB luma PSNR, 0 DART faults (#1586, #2055).
- **Why the J714s rows apply to the J716s:** the J716s ADT `apr0` node (macOS 27.3 IORegistry capture,
  `m5pro-linux-re/captures/studio-artifacts/macos-27.3/m5-ioreg-dt.txt` line 11847) has only `compatible apr,n0`, `reg`,
  `interrupts`, `clock-gates`, `iommu-parent`, the four `function-*` properties and `coprovider-group`: no tunables, no
  calibration, no firmware segments. The macOS driver selects its tables by the engine's device ID, which is a property
  of the die. Upstream reached the same conclusion for T8142 (#1881: rows "belong to the SoC"), whose system rows match
  T6041's but for one value. The J716s's macOS runs `com.apple.driver.AppleProResHW (627)` (kextstat capture).
- **The daily already has everything but the rows.** `j716s-ane2293` (`0c6bb36ed14a`) carries the T6050 variant
  (`75eb2744e2bd`, #1586) and the DT enables `apr0`, its DART and SCODEC on the J716s; it lacks only `76af35c0b826`, so it
  logs `no apple/prores-t6050-init.bin and no built-in rows, engine not used` (read on the Mac today, 2.9 s into boot)
  and SCODEC stays on with `sync_state() pending due to 48d000000.prores`.
- **The driver's override file is a no-kernel path.** `apple/prores-t6050-init.bin` (APRI v1, 2,880 bytes) replaces the
  built-in rows when present. `tools/mk-apri-t6050.py` here builds it from the GPL driver source (not from macOS), and
  re-parses it with a Python copy of `apr_parse_init()`. The container built from `76af35c0b826` is byte-identical to
  the ones built from this branch's tip and from `aurora/integration/aurora` `377060f3688a` (sha256 `d7398815...4b8fad7`),
  and #2055 reports that its arrays rebuild the init file #1586 was validated with byte for byte. The file stays out of
  the repo (register values traced from macOS); it is generated on demand into `/Volumes/m5pro/bench/prores-t6050/firmware/`.
- **Lawful-analysis boundary.** Nothing here disassembles or copies the kext. A local cross-check of the per-DevID tables in
  the J716s's own kernelcache would be possible (offline, results only as "match / differ" and offsets) but is not
  needed while the hardware test can answer the question directly; it is the fallback if the probe or the first job fails.

## Cross-check against T6041 (#3027, merged 2026-11-24: apr0 on the J616c, M4 Max)

- **Same approach, DT-only.** #3027 adds no rows and no driver change: the J616c binds with the driver's built-in T6041
  rows (traced on a J616s, M4 Pro) and logs `ProRes encoder, id 0x40008`; all six profiles at 1080p and 4K encode, decode
  with FFmpeg (`-f image2 -c:v prores`), 0 DART faults, runtime-suspended afterwards. So rows traced on one board of a
  family already run on a sibling board with another die. For the J716s the case is stronger: the J714s rows come from
  the same T6050 die.
- **The rows must not be shared across T6041 and T6050.** Compared from the driver source: SCODEC system 82/82 rows at the
  same offsets, 2 values differ (0x01c, 0x024); core 80/80 at the same offsets, 21 values differ (the 0x118/0x11c sizes and
  the buffer start/length words from 0x188 on); wrapper 62/62 with 5 offsets each side that the other lacks and 45 values
  differ at the shared ones. T6050 also has the 12-row SCODEC control block T6041 lacks. The branch uses the T6050 arrays.
- **Power domain differs, by the ADT.** T6041's engine sits on `SCODEC_STREAMING` (child of SCODEC). The J716s's PMGR has a
  `SCODEC_STREAMING` too (id 0x9e, `0x2809001c0`, parent SCODEC 0x98; not described in our DT), but the J716s ADT gates
  `apr0` on `SCODEC_V` (0x283) and `dart-apr0` on `SCODEC_DART` (0x280), both virtual children of SCODEC (decoded from the
  PMGR `devices` table of the J716s ADT the Windows HV runs pass to the guest,
  `/Volumes/m5pro/bench/win-runs/20261115-163823-n16-smp18-d12m1cr/attempt-1/boot-1/session/adt-guest.bin`). So the daily's
  `power-domains = <&ps_scodec>` on both nodes matches the ADT, as on the J714s where it was validated. SCODEC_STREAMING is
  left in whatever state iBoot leaves it (Linux never touches an undescribed state). If the J716s probe works but the first
  job times out, describing SCODEC_STREAMING (child of `ps_scodec`) and adding it to `apr0` is the first thing to try.
- Same elsewhere: reset through SCODEC, `aux` at core + 0xc0000, DART SID 1, apr1 left out.

## Decode

aurora-silicon/linux #2620 (open, RyanTheTide, head `cc64e5963f65`): a stateful V4L2 decoder node on every APR engine
(0x100-byte decode descriptor, frame parser with bounds checks, several jobs in the ring retired on the engine's
finished-job id, resolution change, hung-ring reset). The stack is based on `76af35c0b826` itself, so it ports with no
T6050-specific change. Its T6050 hardware row was taken on a J775c (M5 Max) on the earlier PRs (#2396/#2462/#2491), not on
this head; the J716s row is new.

## Branch

`j716s-prores-t6050` in `/Volumes/m5pro/linux`, worktree `/Volumes/m5pro/wt/prores-t6050`, on `j716s-ane2293`
(`0c6bb36ed14a`). 18 commits, all `git cherry-pick -x` except the last:

1. `76af35c0b826` T6050 built-in rows (#2055), clean.
2. #2620's decode stack linearised: `4946927f` `7c55de42` `a93c4738` `50d3ab95` `722d7661` `b8c05f91` `9d612f27`
   `00c08beb` `d4093428`, `95319994` (T8142 binding) and `4e2ec4e1` (T8142 variant, which the stack's later commits are
   written against), then `9c55a390` `3e0c7ee3` `938b9eeb` `0f162d28` `cc64e596`. Three picks conflicted where upstream
   has merges; each was resolved with the upstream merge's own tree for the prores files (`9d612f27` and `00c08beb` with
   `a1ad1a897edc`, `4e2ec4e1` with `64b404a494cd`). Result: `drivers/media/platform/apple/prores/` is identical to
   #2620's head (`git diff j716s-prores-t6050 aurora-pr/2620 -- drivers/media/platform/apple/prores` is empty); nothing
   outside that directory and the binding changes.
3. `tools/asahi: prores-dec` (new): drives the decoder node (whole ProRes frames in, packed NV16/P216/NV24/P416 out),
   the decode counterpart of `prores-enc`.

No DTS or config change: `CONFIG_VIDEO_APPLE_PRORES=m` and the J716s enables are already in the daily.

## FFmpeg

`ffmpeg/0001-avcodec-v4l2_m2m-add-ProRes-decoder-and-encoder-wrap.patch` (against FFmpeg `n9.1`, the Mac's version; clone
`/Volumes/m5pro/src/ffmpeg-prores-v4l2`, branch `prores-v4l2m2m`): `prores_v4l2m2m` decoder and encoder through FFmpeg's
existing V4L2 m2m wrappers. 'PRES' and single-plane NV16/NV24/P216/P416 in the format map, the CbCr pointer for
single-plane capture buffers, the V4L2 ProRes profile control from `-profile:v` with the matching MOV sample entry tag,
and P216/P416 decode output for 10/12-bit streams. Needs the kernel's UAPI headers (the 'PRES' fourcc and the profile
control are Aurora-local, not mainline), so it is not upstreamable to FFmpeg before the UAPI lands in Linux.

## Results

(filled in below)
