# Design: an installer "Refresh" action for the J716s (stub refresh, firmware re-extract, Stage 1, pairing recheck)

Status: design only, 2026-11-24. Nothing here was built, run or tested on a Mac. Claims not measured are marked
**[unverified]**. It moves the hand procedure of `host/macos/refresh-stub-firmware.sh` (`check`, `refresh`,
`recreate`, `continue`) and `m5pro-boot stub-checklist` (`contrib/distro/aurora-cli/m5pro-boot`, `stub_checklist`)
into the installer product, on top of the installer branch `j716s-support` (351505f) and the dist10 patches.
The pairing rule it enforces is `contrib/pending/dist10/firmware/PAIRING-RULE.md`.

## 1. What it is for, and what it is not

Refresh brings an installed J716s's **stub** (the small macOS install whose restore bundle gives Linux its
iBoot/mBoot, GPU and DCP firmware) up to a newer macOS build, re-makes the per-Mac firmware files from the new
bundle, re-enrols a known-good Stage 1, and checks that the stub, kernel tables, loader and firmware files still
belong together. It is needed only when a newer mBoot is wanted (for example a build with a fix) **and** the release
says the kernel and loader know it. It is not needed after an ordinary macOS update: the stub keeps its own bundle
(`PLAN.md` 3.3, "macOS updated"; `refresh-stub-firmware.sh` header).

It is not "Repair". The installer's existing repair (`Engine/overlay/src/omarchy_repair.py`,
`repair-installed-system`: validate, rewrite stub and ESP content, validate, bless) re-writes content into the
**existing** stub. A plain refresh of the stub's restore bundle in place fails at bless with bootpolicy error 11
"AP boot mode": the SEP only lets a LocalPolicy that already exists (ours is Permissive, custom boot object) be
rewritten from 1TR, and a new restore bundle needs a new policy (`refresh-stub-firmware.sh` `recreate` comment).
So Refresh is **recreate**: new volume group, new policy, one 1TR ceremony.

## 2. Who does what

| Layer | Runs where | Does | Never does |
|---|---|---|---|
| **Engine (macOS)** | the installer app's privileged engine (Python, `Engine/overlay/src`), booted into macOS 27.3+ | preflight and pairing check; back-up; delete the old stub's volume group; rebuild the stub volumes from the **host macOS's** restore bundle (the engine's `StubInstaller` flow); re-extract firmware (`omarchy_n1`, `omarchy_als`, the rest of `collect_firmware`); write `vendorfw/` to the ESP; regenerate the known-good Stage 1 from the payload and the ESP's PARTUUID; stage the Recovery configuration and `step2.sh`; journal every step | touch `m1n1/boot.bin*`, `windows.bin`, `r1-logs/`, the Linux root, the boot partition, the macOS container, the ESP's partition entry; enrol Stage 1 (only 1TR can) |
| **Recovery app (1TR)** | the stub's paired recoveryOS (native app, `Packaging`/`Recovery`) | the ceremony: owner authentication, custom boot policy (`bputil -nc`), `kmutil configure-boot --raw --entry-point 2048 --lowest-virtual-address 0` with the staged Stage 1 (`BOOT_MODES["raw"]` in `omarchy_recovery.py`), verification, a "ceremony done" mark | build firmware, touch the ESP payload slots |
| **Linux (aurora, `m5pro-boot`, `aura recover`)** | the installed system | first-boot pairing recheck (`nproc`, GPU and DCP log lines, centauri, `aop_als`), `m5pro-boot confirm`, promotion of `boot.bin.prev`; rollback (`m5pro-boot rollback`, `aura recover`) | enrol Stage 1, delete a stub, write firmware to the ESP while booted from a stub it is replacing |

`kmutil` works only from the stub's **paired** recoveryOS (`stub-checklist` step "The ceremony"), which is why the
ceremony cannot move to macOS or Linux.

## 3. What is on the ESP, and what Refresh must preserve

Stage 1 is **not** on the ESP: it is the boot object macOS's `kmutil` enrols into the stub's LocalPolicy. The A/B
Stage 1 chainloads Stage 2 payloads from the ESP's `m1n1/` directory
(`contrib/validated/aurora/tools/ESP-POLICY.md`, `contrib/distro/aurora-cli/README.md`,
`Engine/overlay/src/omarchy_m1n1_ab.py`):

| ESP file | Role | Written by | Refresh |
|---|---|---|---|
| `m1n1/boot.bin` | primary slot: the daily payload (kernel + DTB + initramfs inside) | install, `m5pro-boot install` | **preserve byte for byte** |
| `m1n1/boot.bin.prev` | fallback slot: the last payload known to reach the network; the Stage 1 follows an unreadable or failed primary with it (`chainload.fallback=`, 150 s watchdog) | `m5pro-boot` (rotation only from a running daily that reached the network) | **preserve**; the A/B fallback must still exist when the new Stage 1 boots |
| `m1n1/boot.bin.known-good` | pinned last-resort payload, by hand only | the user | **preserve** (read for rollback, never written) |
| `m1n1/boot.bin.b2` | the older Stage 2 stack kept for boot-from-macOS fallback, by hand only (`ESP-POLICY.md`) | the user | **preserve** |
| `m1n1/windows.bin` | the Windows-on-J716s payload; belongs to another tool (`m5pro-boot`: "read and reported, never written") | `m5w-windows` | **preserve** |
| `vendorfw/firmware.tar`, `.sha256`, `firmware.cpio`, `manifest.txt`, `source.txt` | the firmware baseline Linux unpacks at boot and Recovery restores | install, Refresh | **replace as one transaction** (new files beside, verify, swap) |
| `r1-logs/`, `aurora/stage1-j716s.bin` (the unfilled payload copy), `aurora/recovery/` | logs, the payload's raw Stage 1, the Recovery app | | preserve; `recovery/` only re-staged per the engine's own rules |

Transient names (`boot.bin.new`, `boot.bin.prev.new`) must not exist at rest (ESP-POLICY: at most four `boot.bin*`
payloads). The 500 MB ESP's free space is checked before the swap: the new `vendorfw/` is built beside the old
one (about 2x the firmware size, the FTAB alone is about 31 MB) and the old one is removed only after the new one
verifies.

Because Stage 1 is a deterministic function of the payload's `stage1-j716s.bin` and the ESP PARTUUID
(`omarchy_m1n1_ab.fill_stage1`), the "known-good Stage 1" can be **regenerated** in the engine and compared with
the one on the old stub before deleting it, instead of depending on the hand backup
(`~/Work/stub-backup-<VGID>/boot.bin`).

## 4. Steps

Engine, macOS (all of them journalled, each with an intent record before and a checkpoint after, as
`REPAIR_STAGES` does):

1. **Preflight.** Model `Mac17,8`, macOS >= 27.3 (the stub needs the mBoot 20457.60.65.0.1 fix), AC power, no
   other install in flight, Omarchy stub found and unique (`vol_by_role`-style discovery by role and name), its
   container is `Apple_APFS`, smaller than 8 GB, and not `disk0s1` or `disk0s6` (the iSC and Recovery containers).
2. **Pairing check (the decision).** Host macOS build (`sw_vers -buildVersion`) must be a build the payload lists
   as supported (section 8, the list). Stub build (the stub's `restore/BuildManifest.plist`) must differ from it,
   else "nothing to refresh". An unknown build stops here with the release-notes message. No override in the
   product; a developer flag may exist in the dev build only.
3. **Back-up** (kept, never deleted by the engine): the old stub's restore bundle (`ditto`), its boot directory and
   the Stage 1 file, to a location the user can see; free space checked first. Compare the regenerated Stage 1 with
   the old one and record both digests in the journal.
4. **Delete the old stub's volume group** (`diskutil apfs deleteVolumeGroup`; the exit code -69495 about a Preboot
   directory is harmless, per the script). Point of no return for the old stub: macOS still boots, Linux cannot
   until the ceremony. From here the journal state is "stub missing".
5. **Rebuild the stub** from the host macOS (new VGID, new restore bundle, `Finish Installation`, Recovery
   volume). Seed a Data volume first, since the engine's discovery finds the container by a volume named after the
   stub. The container (e.g. `disk3`), the ESP, the Linux root and macOS are not touched.
6. **Re-extract firmware** from the **new** bundle: N1 FTAB (`omarchy_n1.collect`), ambient light calibration
   (`omarchy_als.read_raw_calibration`), and the rest of the engine's collection. Refuse on any pairing failure in
   `PAIRING-RULE.md` (manifest not this board's, bundle build != running macOS, per-unit manifest). Build the new
   `vendorfw/` beside the old, verify each digest, then swap. A failed N1 step costs the radio, not the refresh,
   unless the template requires it (`required_m5_peripherals`), as at install.
7. **Stage 1 and the ceremony inputs.** Fill the Stage 1 for the existing ESP PARTUUID (`fill_stage1`, fallback
   `m1n1/boot.bin.prev`, 150 s watchdog), place it on the new stub with the Recovery configuration and `step2.sh`
   (`_write_step2`: custom boot policy), re-stage the Recovery app, select autolaunch.
8. **Hand-over.** Journal state "ceremony pending". The app tells the user to shut down, hold the power button,
   choose Omarchy, and finish in Recovery. Never reboots the Mac itself.

Recovery app (1TR): authenticate the owner; custom boot policy; enrol the Stage 1 with `kmutil` (raw mode); verify
the policy; write "ceremony done" to the stub; ask to restart. If the first attempt reports a bootpolicy error, show
the one-line cause and offer "Try again", never "skip".

Linux, first boot after the ceremony:

9. `m5pro-boot status`: slot `primary`, no `...-after-failure` suffix; `nproc` = 18; dmesg shows the GPU build line,
   no DCP "not started", centauri trained, `aop_als` found its file; `m5pro-boot confirm`. Only then
   rotate `boot.bin.prev` from this boot (never from a fallback boot).
10. **Recheck pairing and close.** Compare the booted `/chosen/firmware-version` with the host build the refresh
    targeted; write "refresh complete" and the new build to `vendorfw/source.txt`. A mismatch is reported, not fixed.

## 5. State machine

| State | Entered when | Mac boots | Failure inside the state | Recovery |
|---|---|---|---|---|
| S0 healthy | a paired install | Linux (A/B), macOS | none | none |
| S1 preflight ok | step 2 passes | as S0 | any refusal | nothing changed; message names the cause |
| S2 backed up | step 3 checkpoint | as S0 | no space; copy mismatch | nothing deleted yet; free space, retry |
| S3 old stub deleted | step 4 started | **macOS only**; Linux cannot start (no stub) | interrupted mid-delete, "volume group half gone" | resume: `continue --container diskN` equivalent; engine rediscovers the container (no System volume to find) and goes to S4. Backups from S2 are the way back |
| S4 new stub built | step 5 checkpoint | macOS only | prep failed (partial bundle) | rerun step 5 from the container; the failed bundle is kept aside as `restore.failed.<pid>`, not deleted |
| S5 firmware written | step 6 checkpoint | macOS only | refusal in the extractor; ESP full; swap interrupted | old `vendorfw/` still intact until the swap's last rename; re-run step 6. N1-only failure: continue with a warning |
| S6 ceremony inputs staged | step 7 checkpoint | macOS only | Stage 1 refuses (size over 0x430000, no A/B patch) | image defect: stop, report, S3 backups restore the old stub by hand |
| S7 ceremony pending | step 8 | macOS only until 1TR done | user abandons Recovery | the Mac still boots macOS; reboot to 1TR again later; state persists |
| S8 ceremony done | Recovery writes the mark | Linux (new stub) | `kmutil` error; wrong paired recoveryOS | "Try again"; kmutil works only from this stub's recoveryOS; macOS once to clear iBoot's failure count if boots failed repeatedly |
| S9 first Linux boot | step 9 | Linux | failed boots, fallback slot used, 1 CPU, no GPU | A/B: `boot.bin.prev` boots by itself; macOS `r1-deploy.sh restore prev`; `aura recover`; if the stub itself is wrong: refresh again from S1 |
| S10 paired, promoted | step 10 | Linux | pairing recheck fails | stays S9 (no promotion); report; roll the stub back by the S2 backup only by hand |

The journal records the current state and the digests; the app can resume from any state after a crash or a
cancelled Recovery session (the installer already refuses to replay an ambiguous content write:
`AmbiguousRepairState` in `omarchy_repair.py`).

## 6. Failure points that deserve a specific message

- Host macOS build unknown to the payload: "This update is not supported yet; your Linux keeps working. Do not
  refresh." (The most common and most harmless case.)
- Bless/bootpolicy error 11 "AP boot mode" on an in-place attempt: never offered; the product only does recreate.
- Interrupted between S3 and S5: Linux does not start until the ceremony finishes; say so before step 4 and get an
  explicit confirmation (section 7).
- ESP too full for the second `vendorfw/`: stop at S2, tell the user how much to free; never delete `boot.bin*`.
- N1 table refused: radio unavailable after the refresh; the rest completes.
- Ceremony run from the wrong recoveryOS: `kmutil` cannot enrol; the app names the stub to choose.
- The Mac booted macOS between ceremony and first Linux boot: harmless; booting macOS clears the PMU boot-error count.

## 7. Confirmation and safety

A single confirmation sheet before step 4 states: Linux will not boot until the ceremony finishes, the old stub is
kept as a backup at a named place, macOS is not touched, expected time (rebuilding the stub took minutes on the hand
procedure **[unverified]** for the product), and a battery/AC requirement. Destructive scope is only the stub's own
volume group, selected by role and by the journal's recorded VGID, never by name alone. The engine never deletes
anything on the ESP except the transient names it created itself.

## 8. What the payload and the catalog must carry (proposal)

- A list of host-macOS builds a refresh may target, **derived by the image builder from the kernel's GPU/DCP tables and
  the loader's firmware table**, not typed by hand, so the three cannot disagree (`PAIRING-RULE.md`, the triangle).
  Today the equivalents are `SUPPORTED_FW` in `m5pro-boot` (prefixes `mBoot-20457.41.`, `mBoot-20457.60.`) and the
  engine's IPSW rows; there is no single source **[open]**.
- The catalog's `supported_fw` stays exact (`PLAN.md` 3.2 step 4): "27.3" plus the build in the IPSW row.
- The Recovery app shows the button only when the host build is in the list and differs from the stub's.

## 9. Tests the engine would need

Offline, in `Engine/overlay/tests` style (fake disk utility, temporary ESP, synthetic restore bundles, no process):

1. Preflight refusals: wrong model, macOS < 27.3, AC off, no stub, two stubs, container `disk0s1`/`disk0s6`,
   container over 8 GB, not APFS.
2. Pairing: host build not in the list; equal to the stub's; list absent from an older payload; unknown mBoot.
3. Journal: intent before action, checkpoint after, resume from every state S1..S8, ambiguous write refuses replay,
   a journal for another plan digest refuses.
4. Backup: copy compared, no space, backup never deleted, the old Stage 1 equals the regenerated one (and a changed
   one stops the run).
5. Volume-group deletion: only the recorded VGID; exit code -69495 tolerated; any other nonzero stops; an interrupted
   delete resumes from the container.
6. ESP preservation: a fixture ESP with `boot.bin`, `.prev`, `.known-good`, `.b2`, `windows.bin`, `r1-logs/` is byte
   identical after a full run and after a failure at each step; a stray `boot.bin.r3q` refuses (ESP-POLICY).
7. `vendorfw/` swap: new beside old, verify, rename, power-cut at each rename leaves a readable baseline; checksums
   in `firmware.tar.sha256` and `manifest.txt` match; free-space refusal.
8. Firmware: the extractor's refusals through the engine (bundle build != running macOS, per-unit manifest, wrong
   chip/board, digest mismatch, missing calibration), N1 optional vs required.
9. Stage 1: size ceiling 0x430000, A/B patch required, PARTUUID canonical lowercase, fallback path not equal to the
   primary, watchdog <= 170 s (`test_omarchy_j716s.py` already covers the module; add the Refresh wiring).
10. Ceremony inputs: `step2.sh` has the custom boot policy; the Recovery configuration names the new VGID; no
    machine UUID, credential or calibration is compiled into the app (as `omarchy_recovery`'s docstring requires).
11. Recovery-app side (native tests): the mark is written only after `kmutil` success; wrong recoveryOS is detected.
12. Linux side (`contrib/distro/aurora-cli/tests`): `stub-checklist` agrees with the engine's list; promotion only
    from a primary-slot boot; rotation refuses on a fallback boot.
13. Simulation: extend `Development/simulate-j716s.py` with a refresh run (no disk, no process) and the
    "nothing to refresh" and "unknown build" outcomes.
14. Hardware qualification (not offline): one real refresh from 26C5035r to a second build only after the kernel and
    loader know it; one interrupted refresh at S3; one abandoned ceremony; the `boot.bin.prev` fallback after a
    deliberately bad payload.

## 10. Open questions

- Does the host macOS's own Preboot bundle always carry the J716s's `centauri.j716sap.im4m` after an update?
  (`PLAN.md` 2.6 says it is there on an installed macOS; the public restore image may not carry it **[unverified]**.)
- Can a refresh to a *final* 27.3 still be personalised once Apple stops signing the seed (`PLAN.md` 3.2)? Apple's
  decision **[unverified]**.
- Where the supported-builds list is generated (kernel tables vs loader vs catalog) so there is one source.
- Whether the Recovery app's repair path (`aura recover`) restores `vendorfw/` from the install-time baseline or the
  refreshed one after a refresh: the baseline must be re-recorded at S10 (not read for this board yet,
  `docs/j716s-qualification.md` "Recovery").
