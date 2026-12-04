# speakers-upd (2026-11-24): the J716s speaker stack on today's upstream

Area `speakers`. Owner-approved update of the kernel ceiling code and the speakerguardd packages to upstream as of
2026-11-24. Nothing here has been installed or played on the MacBook; the attended request is
`/Volumes/m5pro/bench/requests/speakers-upd-1.md`. Bench folder: `/Volumes/m5pro/bench/speakers-upd/`.

## 1. Kernel: linux #1862 against our three macaudio commits

Branch `j716s-speaker-ceiling` (worktree `/Volumes/m5pro/wt/speaker-ceiling`) = `j716s-ane2293` (`0c6bb36ed14a`, the
daily) + the two commits of #1862, both with conflicts resolved by hand:

| Commit | Upstream | Conflict | Resolution |
|---|---|---|---|
| `9f881bcfddd7` | `3fa618e415f6` lift a fixed ceiling only for a speaker lease | `macaudio_vlimit_unlock()`, against the J716 ceiling of `a2a74ddd6aac` | see below: the new helper keeps `max_vol` |
| `8347c2107570` | `226c7903c978` hold a fixed ceiling only at its amp level | `struct macaudio_platform_cfg`, against `grant_lifts_ceiling` of `19fb463dc33e` | both fields kept |

`73bf95b11917` (ramp-down starts below the operating gain) did not conflict and is unchanged.

**The hazard in the first commit.** Upstream's new `macaudio_sn012776_vlimit()` returns `SN012776_0DB` for any unlocked
machine that is not lease-only. Our J716 entry is not lease-only (`spk_fixed_ceiling` cannot be combined with v2's
sense PCM) and relies on `macaudio_max_vol()` instead. Taking the helper as written would move the J716's limit
outside a grant from raw 141 (-30 dB) to raw 201 (0 dB). The resolution:

```c
	/* macaudio_sn012776_vlimit() */
	if (unlock)
		return SN012776_DB(min(cfg->max_vol, 0));        /* upstream: SN012776_0DB */

	/* macaudio_vlimit_unlock(), AMP_SN012776 */
	max = macaudio_sn012776_vlimit(ma->cfg, unlock, macaudio_spk_leased(ma));
	if (unlock && !macaudio_spk_lease_only(ma->cfg))
		max = min(max, SN012776_DB(macaudio_max_vol(ma)));  /* speaker_max_db can only lower it */
```

For every machine without `max_vol` (all upstream boards) `min(0, 0) = 0`, so upstream behaviour is unchanged there.

**The J716s ceiling, before and after.** SN012776 "Speaker Volume": raw = 201 + 2 x dB (0.5 dB steps; raw 1 is the
-100 dB floor). J716 entry: `max_vol = -30`, `safe_vol = -30`, `grant_lifts_ceiling = true`, no `spk_fixed_ceiling`.

| State | Before (daily `0c6bb36ed14a`) | After (`j716s-speaker-ceiling`) |
|---|---|---|
| Locked, no daemon | 1 (floor) | 1 (floor) |
| "Speaker Volume Unlock" held (speakersafetyd) | `DB(min(-30, 0, speaker_max_db))` = 141 | `min(DB(min(-30, 0)), DB(macaudio_max_vol))` = min(141, 141) = 141 |
| "Speaker Protection" lease, not granted | 141 | 141 (the helper ignores `leased` on a non-lease-only machine) |
| Lease granted (v2) | `macaudio_spk_set_limit(DB(op_db))`, op_db 0 dB = 201, amps set to 0 dB | unchanged code: 201 |
| Withdrawal (release, lapse, sleep, owner gone) | back to 141 after the safe level | unchanged code: 141 |
| `macaudio.speaker_max_db=-40` | 121 outside a grant, grant at -40 dB | 121, grant at -40 dB |
| Amp level check | level from the loader 0..20 admitted, missing refuses | the same (`spk_ceiling_level` applies only with `spk_fixed_ceiling`) |

No state rises; nothing falls either. The grant's 0 dB is today's behaviour (v2 requires full scale and attenuates in its
own graph); #1862 does not touch it. The live MacBook agrees with the "before" column: every "Speaker Volume" reads
`max=141` with value 0 at idle, every "Amp Gain Volume" 15 (18.5 dBV, 0.5 dB steps).

KUnit: new case `apple-speaker-admission/macaudio_admission_j716_keeps_max_vol` asserts the J716's limit is 1 when locked
and 141 (`SN012776_DB(-30)`) when unlocked, leased or not; upstream's `fixed_ceiling_is_lease_only` and
`levels_fixed_ceiling` run as they are. Results: section 4.

Build: job `spkceil-build-20261124-091056-28976` rc 0, `7.3.0-g1eae3b596811-dirty` (`Image` sha256 `41e2f725...a488`,
`/Volumes/m5pro/out/speaker-ceiling`). The worktree's tracked files equal HEAD; the `-dirty` suffix most likely comes from
the KUnit job that ran in the same worktree during the build. Not proposed for install: the J716s behaviour is unchanged,
so the two commits can ride the next daily.

## 2. Packages: speakerguardd main 9065b232 (was 04169c44)

Built in an Arch Linux ARM container (menci/archlinuxarm, rust 1.100, python 3.14), `makepkg --nodeps`, check() on:
job `spkpkg-20261124-091955-43722` rc 0 (`/Volumes/m5pro/bench/speakers-upd/pkg/out/inside.log`).

| Package | Old (installed on the J716s) | New | check() |
|---|---|---|---|
| speakerguardd-v2 | 1.0.0alpha.1-41.1 | 1.0.0alpha.2-8.1, sha256 `316ef73cadeae5799f14ced30ca4af38f27138b90efc9f518e5c9a952f3ad069` | cargo 793 passed / 0 failed; python suites 112 + 99 + 22 + 58 OK (test_session.py added) |
| aurora-speaker-upgrade | 0.1-17 | 0.1-18, sha256 `6e7de18ba1e2d4ddb48dfbf56488602fc07d0e1a3b671a3295f4343c5f14259a` | 80 tests OK (1 skipped) |
| aurora-audio-j716 | not installed (the UCM files are on the Mac by hand) | 0.1.0-2, sha256 `faf6589bf2272525a6fe99a99e02ba86d139f9a075e16c7d80c30f9c8d5c38f2` (`pkg/out-aj716/`, job `spkaj716-20261124-104204-38145`) | arch any, no check |

The `aurora-audio-j716` in `pkg/out/` (sha256 `fbebfc6f...`) is stale: it was built before `j716/Headphones.conf` got
the #26 change (only its comment had been edited). Use `pkg/out-aj716/`. That package depends on `aurora-audio` and
`alsa-ucm-conf-aurora`, which the J716s root does not have, so the request copies the one changed UCM file instead.

What changed upstream that reaches the J716s:
- BuzzKill detector law (#244, #249, #252): AID41 has no BuzzKill unit. The compiled blob is identical (below), so none of
  it runs on the J716s.
- Tuning source (#248, #253, #255): the upgrader now reads only Apple's pinned macOS 27.2 restore image (route 1, the Mac's
  own System volume, which the J716s used on 2026-11-15 with 26C5035r, is gone). `python-cryptography` becomes a hard
  dependency of aurora-speaker-upgrade (not installed on the J716s; extra 50.0.2-2 plus python-cffi and
  python-pycparser, same python 3.14.10).
- Idle speaker path (#176): the protect stage stops with the last stream, a
  `sgv2.hold.j716` null sink keeps it running between a stream's end and the grant's end, the supervisor polls slower
  while idle. The thermal state carries across streams and instances (sgv2-lv2 hand-off, unit test
  `activate_keeps_the_thermal_state_across_streams_and_instances` passes in check()).
- The `50-aurora-speaker-upgrade.conf` drop-in is gone (d9b0061): the unit's own `ExecStartPre=speakerguardd-gate
  interface` already writes the same interface setting and fails the start if the kernel refuses.
- gate.json: playback-row policy for LSID units (AID41 runs Spp3 only, no LSID companion: not affected); voicing bounds now
  keyed by AID (AID41 had and has none); `voicing_pre` unchanged.

## 3. The J716s's tuning and limits, old vs new

Inputs: the Mac's installed bundle (AID41, 26C5035r, unit-bound), its live device tree and self-check record.

| Check | Result |
|---|---|
| Old compiler, installed bundle | `31c4ef80367e...b9f7` = the Mac's live `/var/lib/speakerguardd/params.bin` |
| New compiler, installed bundle | `31c4ef80367e...b9f7`, `blob` diff 0 fields, tuning `dump` identical |
| New upgrader collect from 27.2 (26B123, 26 MiB fetched by ranges) + new compiler | `31c4ef80367e...b9f7`, 0 fields; bundle: 39 files identical, manifest differs (build), `buzzkill-quadrature.bin` added and unused |
| Limits in the blob (all three) | thermal limit 140 C + 10 C hard headroom per channel, safe tlim 100 C (-15 C, 10 min), ambient 50 C, full scale 11890 mV, displacement/CPMS control off |
| voicing-check (new, installed bundle and 27.2) | pass: limiter lanes within their saved ceiling, silence, macOS parity worst +0.073 dB |
| identify (provisioning's provenance check) | verified, kind Installer, unit-bound, digest `0d8c5ffb...` = the Mac's provision.bind |
| Wiring from the live DT | hash `cbba18ec53f0a442` old and new, units 0-5 |
| Generated PipeWire graph | old = the Mac's running graph; new adds only the hold sink and drops always-process/passive on the protect stage (42 lines) |
| Kernel ceiling | unchanged in every state (section 1) |

No limit gets looser. After install, provisioning recompiles once (the compiler key changes) and gets the same blob; the
installed bundle can stay, no re-collect is needed.

## 4. KUnit

Job `spkceil-kunit-20261124-091530-35834` rc 0: 75/75 passed (arm64 QEMU, LLVM), including
`apple-speaker-admission/macaudio_admission_j716_keeps_max_vol` and upstream's `fixed_ceiling_is_lease_only`,
`levels_fixed_ceiling`. Log: `/Volumes/m5pro/bench/speakers-upd/kunit/kunit-speaker-ceiling.log`.

## 5. alsa-ucm-conf-asahi #26 and omarchy-mac-pkgs #188

- #26: `contrib/validated/desktop/audio/ucm/j716/Headphones.conf` now sets `Jack ADC Preamp Capture Volume` 1 (+10 dB,
  was 2) and drops `CaptureMasterElem "Jack ADC Preamp"`, as upstream 583f8d6. Headset capture only; not yet on the Mac
  (live copy sha256 `d0ed5418...`, new `f5fa745b...`).
- #188 (skip speakersafetyd on a Mac without a profile): nothing to take; the J716s has `speakersafetyd/apple/j716.conf`
  and speakersafetyd is installed but disabled (v2 owns the speakers).
