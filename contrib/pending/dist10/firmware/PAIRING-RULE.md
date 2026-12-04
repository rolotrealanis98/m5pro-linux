# The firmware pairing rule for the J716s (gap-map row `dist.firmware`)

Status: written 2026-11-24 from what this repository already records. No hardware was touched for it. A claim
that nothing here measured is marked **[unverified]**. Sources are cited by path (all relative to the repository
root) so each line can be checked.

## For users (one page)

Three things must belong together on your MacBook Pro 16-inch (M5 Pro, Mac17,8):

1. **The Linux stub's firmware** (the "stub": the small macOS install Omarchy boots Linux from). It must be built
   from **macOS 27.3 beta 1 (build 26C5035r) or later**. An older stub starts Linux on **one CPU**.
2. **The kernel and loader that Omarchy ships**. They know the GPU and display firmware of exactly the stub builds
   listed in the release notes. A stub built from a build they do not know loses the GPU and the display driver.
3. **Two files taken from your own Mac**: the Wi-Fi/Bluetooth table and the ambient light calibration.
   `contrib/pending/dist10/firmware/m5pro-extract-firmware.py` makes them on your Mac. They are yours: never share them.

What to do:

- **Install, or refresh the stub, only from the macOS version the release notes name** (today 27.3 beta 1,
  26C5035r). Do not "update to the newest" first and install second: a different build may not be known yet.
- **Updating macOS later does not change the stub** (it keeps its own copy of the firmware), so Linux keeps working.
  Do not refresh the stub after a macOS update unless the release notes say your new build is supported.
- **Run the firmware extractor on the same Mac, from the macOS that is installed when you run it**:
  `python3 m5pro-extract-firmware.py --dry-run`, then `--out ~/j716s-fw`. It refuses (and writes nothing) when the
  Mac, the macOS version or the build do not fit. A refusal is the answer, not an error to work around.
- Never post those files, `ioreg` dumps, serial numbers or a restore bundle. See "Never publish" below.

What you see when something does not fit:

| You see | Probably |
|---|---|
| Linux runs on one CPU | the stub was built from macOS older than 27.3 beta 1 |
| no GPU, no desktop acceleration; display stays a plain framebuffer or the display driver does not start | the stub's build is not one the kernel knows |
| no Wi-Fi or Bluetooth | the FTAB file is missing, from a different macOS build than its manifest, or the radio was left warm (power off fully, wait 15 s) |
| the light sensor reports nothing | the calibration file is missing |

## For maintainers

### The five parts and what ties them

| Part | Key | Where it lives | Per what |
|---|---|---|---|
| Stub firmware (iBoot/mBoot stage 2, GPU and DCP firmware that iBoot preloads) | the stub restore bundle's build: 27.3 beta 1 = **26C5035r**, mBoot **20457.60.65.0.1** | the stub's Preboot `restore/` bundle, cloned from the host macOS when the stub is built (`contrib/pending/installer/PLAN.md` 2.6, 3.2; `host/macos/refresh-stub-firmware.sh` header) | per stub (frozen at creation) |
| Kernel firmware tables | GPU: the G17S InitData variant chosen by firmware identity (`V26B123_M5`, `V26C5035_M5`); DCP: `apple,firmware-compat` string and the method table for it | `contrib/validated/aurora/prs/gpu-27.2/PR-m5-gpu-27.2.md`, `.../dcp-27.3/PR-dcp-27.3.md` | per kernel build |
| m1n1 / aura hand-off gate | which firmware builds the loader publishes GPU/DCP state for; sets `apple,firmware-version` and `apple,firmware-compat` | `PLAN.md` 2.6 ("the dependency is a triangle that the release must keep closed"); `contrib/distro/aurora-cli/README.md` ("aura pins one DCP/GPU image per firmware digest"); `PR-dcp-27.3.md` "Compat string" | per loader build |
| N1 FTAB (Wi-Fi/Bluetooth) | the restore bundle's `ftab.bin` + `centauri.j716sap.im4m` of the **same** macOS build; the manifest's per-image SHA-384 digests must match the FTAB | built on the user's Mac: `m5pro-extract-firmware.py`, `Engine/overlay/src/omarchy_n1.py` (installer), `contrib/pending/wireless/aurora-n1/w3/mk-ftab-w3.py` | **per board and per macOS build, not per unit** (`w3/REPORT.md` "Result"; `PLAN.md` 2.6). The gap-map text "per-unit" for the FTAB is stale |
| Ambient light calibration | `CalibrationData` of the `als` IORegistry node | `ioreg -r -a -n als -l` on the unit; `Engine/overlay/src/omarchy_als.py`, `contrib/distro/pkg/m5pro-firmware/m5pro-als-cal` | **per unit** (factory data); a calibration from another Mac must never be substituted (`omarchy_als.py` module docstring) |

The rule, in one line: **the stub build, the kernel's GPU and DCP tables, and the loader's hand-off list must name
the same build; the FTAB must come from one macOS build whose manifest covers it; the calibration must be this
unit's own.** The first three are a triangle (`PLAN.md` 2.6): the catalog's `supported_fw`, the kernel tables and
the loader's gate change together, in that order of readiness (below).

The FTAB is loaded by Linux, not by iBoot, so it does **not** have to match the stub's build, only its own
manifest (`PLAN.md` 2.6). Whether a FTAB from a *newer* macOS build than the stub still trains the N1 with the
kernel's current driver (protocol 27, platform-id 0xc6050, `w3/REPORT.md`) has not been measured **[unverified]**.

### What happens on each mismatch

| Mismatch | Symptom | Evidence |
|---|---|---|
| Stub built from macOS < 27.3 beta 1 (mBoot older than 20457.60.65.0.1) | Linux brings up **1 CPU** (`smp: Brought up 1 node, 1 CPU`), even with a custom raw boot object | `docs/boot-and-recovery.md` lines 180 and 288; `docs/smp-t6050-raw-path.md` (Apple 27.3 beta 1 release note, "single core"); `PLAN.md` 3.2 (measured). The engine refuses a 27.2 host (`min_iboot`). |
| Stub build unknown to the GPU tables | the GPU driver does not admit the firmware (`Firmware::Identified` lists only known digests); a wrong InitData graph is rejected by the firmware ("Host and FW Interface is mismatched") | `PR-m5-gpu-27.2.md` "The problem". Known-good log line on a match: `GPU firmware build: 26C5035r for T6050 G17S` (same file). 27.2 and 27.3 share a version word, only the firmware identity tells them apart. |
| Stub build unknown to the DCP method table | `DCP firmware-compat X not started: no ID known for N methods`; the display driver never starts. `apple,firmware-compat` is gated exactly | `contrib/validated/integration/RESULTS.md` line ~2750; `contrib/validated/aurora/ANALYSIS.md` line 179 |
| Loader (m1n1/aura) hand-off does not know the stub build | GPU/DCP are not handed to Linux or `firmware-compat` is not published; the same result as the two rows above. How strictly each loader refuses is **[unverified]** for builds beyond 27.0/27.2/27.3b1; `PLAN.md` says m1n1 "should hand over only on a firmware build it identifies" | `PLAN.md` 2.6; `m5pro-boot stub-checklist` (`SUPPORTED_FW` = prefixes `mBoot-20457.41.` (27.2) and `mBoot-20457.60.` (27.3 beta 1)) |
| N1 FTAB missing | centauri modules stay blacklisted until the file exists; "required firmware unavailable"; no `wlan0`/`hci0` | `PLAN.md` 2.6 (`omarchy-aurora-firmware`); `w3/REPORT.md` PASS/STOP list |
| FTAB without the manifest ticket, or a manifest of another build or board | N1 ROM refuses it: `N1 automatic startup failed in phase0: -5` | `w3/REPORT.md` "Result"; `m5pro-extract-firmware.py` refuses these before writing |
| N1 left warm from the previous boot | `phase0: -16` | `w3/REPORT.md` run step 4 (power off fully, wait 15 s) |
| N1 firmware leaves its running stage by itself (no pairing fault; found 2026-11-24) | Wi-Fi dead until reboot | `contrib/community/gap-map.csv` row `wifi.basic` (same signature as the next9 and AirDrop halts); not a pairing problem, listed so it is not mistaken for one |
| ALS calibration missing | the light sensor reports nothing; install is otherwise whole | `docs/j716s-qualification.md` in the installer ("Ambient light"); `contrib/pending/peripherals/REPORT.md` |
| ALS calibration from another unit | wrong scale **[unverified]**; excluded by design: the extractor reads only this Mac's node | `omarchy_als.py` |

### How to check (commands)

On macOS (the Mac the firmware comes from):

```
sw_vers -productVersion; sw_vers -buildVersion              # 27.3 and 26C5035r for the seed build
plutil -extract ProductBuildVersion raw /System/Volumes/Preboot/*/restore/BuildManifest.plist
python3 contrib/pending/dist10/firmware/m5pro-extract-firmware.py --dry-run     # the refusals are the checks
sudo host/macos/refresh-stub-firmware.sh check              # stub bundle build vs the running macOS (changes nothing)
```

On Linux (the stub that booted):

```
m5pro-boot stub-checklist [--json]          # /chosen/firmware-version (stub mBoot) vs /chosen/system-firmware-version (LLB), supported table
cat /sys/firmware/devicetree/base/chosen/firmware-version; echo
nproc                                       # 18 on a 27.3 stub, 1 on an older one
dmesg | grep -iE 'GPU firmware build|firmware-compat|not started|centauri|phase[0-9]|Wi-Fi firmware|aop_als'
cat /sys/firmware/devicetree/base/chosen/m5pro,boot-slot; echo   # primary, fallback, ...-after-failure
```

The pairing is right when: `nproc` is 18, dmesg names the GPU build (`26C5035r ... G17S`) and no "not started"
DCP line, the centauri lines show no `phase0` error, and `aop_als` finds its file.

### When macOS 27.3 ships final (PLAN.md 3.2, the four steps)

1. Add the final build's `IPSW(...)` entry and put it in `supported_fw` and `os_firmware`.
2. On the machine: a stub from the final image must give 18 CPUs and m1n1 must identify its GPU and DCP firmware.
   If the builds differ from 26C5035r, the kernel gets the matching InitData and `firmware-compat` entries and m1n1
   the identification **before** the catalog switches.
3. New installs use the final build only. The seed entry stays for repairs of seed-stub installs while Apple still
   personalises it (whether a seed build can still be personalised after the final release is Apple's decision,
   **[unverified]**; installed stubs are not affected, their policy is on disk).
4. Pin exact versions, never ">= 27.3": a later mBoot can change the raw-object path again.

Also on that day: run `m5pro-extract-firmware.py` on a Mac with the final build and compare the FTAB build; add the
final mBoot prefix to `SUPPORTED_FW` in `contrib/distro/aurora-cli` only after aura's table and the kernel's
`hw/t6050.rs` know it (README "Known limits"). A final build that matches the seed's GPU/DCP firmware digests may
need no kernel change; that is **[unverified]** until the digests are compared.

### What a macOS update does and does not change

| Part | After a macOS update |
|---|---|
| The stub (its mBoot, GPU and DCP firmware) | **unchanged**: it keeps its own Preboot restore bundle (`PLAN.md` 3.3 "macOS updated: nothing"; `refresh-stub-firmware.sh` header) |
| `/chosen/system-firmware-version` (LLB) | moves with the update; the stub's `/chosen/firmware-version` does not |
| Kernel GPU and DCP tables, loader gate | unchanged: they follow the *stub*, not the host macOS |
| FTAB already on the ESP | unchanged and still valid for the driver it was made for **[unverified]** against a newer kernel driver |
| The running macOS's own Preboot restore bundle (what the extractor reads) | expected to follow the new build **[unverified]**; the extractor refuses a bundle whose build is not the running macOS's ("version mismatch") |
| ALS calibration | read from the unit again; expected identical (factory data) **[unverified]** |
| A stub refresh (`refresh-stub-firmware.sh recreate`, then the 1TR ceremony) | the only way to move the stub to the new mBoot; do it only when the release notes list the new build (see `REFRESH-ACTION-DESIGN.md`) |

### Never publish

Never in a repo, issue, PR, chat, evidence bundle or log excerpt:

- `apple/centauri/j716s-ftab.bin`, `centauri.j716sap.im4m`, the restore bundle's `ftab.bin`, anything made from them.
- `apple/aop-als-cal.bin` and any `CalibrationData` value.
- `firmware.tar`, `firmware.cpio`, `manifest.txt` with digests of a real unit, the stub's `restore/` bundle, kernelcaches,
  `armfw_*`/`t605xdcp` images, IPSW-derived blobs, syscfg.
- Serial numbers, UDIDs, ECIDs, `LocalPolicy`, SEP or boot-policy data, full `ioreg` or `system_profiler` dumps,
  device-tree dumps that carry per-unit values (MAC addresses, calibration).
- Hashes of the above are not a safe substitute in public text if they identify a unit; say "matched" instead.

`m5pro-extract-firmware.py` prints names, sizes and the first 16 hex digits of each output's SHA-256 only, and stores
no identifier.

### Open items

- The gap-map `dist.firmware` text says the FTAB is "personalised per unit"; the evidence above says per board and
  per macOS build. (Not edited here: gap-map.csv is the owner's file.)
- Whether the J716s's own Preboot bundle on a shipped Mac carries `centauri/centauri.j716sap.im4m`
  (`PLAN.md` 2.6 notes the public restore image may not) is true on the development Mac (`w3/REPORT.md`); the
  extractor stops with a clear refusal when it is not there.
- The loader's refusal behaviour for an unknown stub build (above) needs one test boot on a stub built from a build
  the loader does not list.
