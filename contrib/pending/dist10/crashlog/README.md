# boot.crashlog: crash evidence the Mac can deliver without the desk adapter (dist10)

Built and tested offline (11 tests, `python3 -I -B tests/test_crashlog.py`); the autopsy was also run read-only on the Mac against its real
journal and PMU values. **Not installed on the Mac.**

## Options evaluated (evidence in brackets)

| Option | Verdict |
|---|---|
| RAM pstore/ramoops in ordinary DRAM | dead: iBoot zeroes the ECC DRAM on every boot (CRASHLOG-PRAM 2026-11-07, `contrib/validated/integration/RESULTS.md`) |
| ramoops in iBoot's `/pram` region (m1n1 0028) | dead: iBoot consumes and clears it (same run) |
| EFI pstore | `CONFIG_EFI_VARS_PSTORE=y` but the payload boots with no EFI runtime: nothing to write to |
| pstore/blk on the NVMe | the panic path cannot sleep and the Apple NVMe driver has no panic write; not buildable without a new driver path |
| NVRAM / SMC panic record | protocol unknown (gap-map: XL); not started |
| Kernel netconsole over Wi-Fi | works only while the kernel is alive: the centauri Wi-Fi driver is mac80211-based, transmit goes through `wake_tx_queue` and the IPC ring, none of which runs in `panic()`. Pre-panic and WARN/oops lines get out; the panic text itself does not. Needs the Studio on the Mac's LAN; not done as the main path |
| **Userspace shipper over Tailscale or LAN (this item)** | the Mac sends the kernel ring buffer from the start of the boot, the journal warnings and a 10 s heartbeat to the Studio over TCP; works anywhere on the tailnet with no adapter; covers every freeze where the kernel and the network stack still run (the partial hangs), and tells the Studio *when* the heartbeat stopped |
| **Next-boot autopsy (this item)** | covers the hard freeze nothing can transmit from: `m5-crashlog autopsy` combines stage-1's slot (`chosen/m5pro,boot-slot`), the PMU scratchpad (`m5pro,pmu-scrpad`: byte 1 = failure counted, byte 2 = stage the boot died in: 0x30 kernel/initramfs, 0x31 initramfs, 0x32 hand-over, 0x33 after root, 0x34 after network, 0x35 liveness reset), the previous boot's journal and pstore into one verdict: CLEAN, COUNTED-RESTART, FROZE (with where), PANIC, ABRUPT-END, LIVENESS-RESET, UNKNOWN. Real finding: the error stage is **stale** after a clean boot (the Mac shows 0x34 with a clean previous boot), so it counts only when the slot says `*-after-failure` or the failure count byte is non-zero; the tool encodes that |
| journald sync drop-in (`SyncIntervalSec=3s`) | the journal normally loses up to ~30 s (5 min default sync) at a freeze; this keeps the last seconds on disk for the autopsy; cost: small writes while logging |

Result: no adapter is needed for (1) a frozen or reset boot: the autopsy runs on the next boot and, once Wi-Fi is up, the shipper sends it to the Studio together with
the new boot's log (the fallback boot reports its predecessor); (2) a live partial hang: the stream and heartbeat stop at the freeze time; (3) with `m5pro-liveness`
(boot-ab/) the hang ends in a deliberate reset that leaves sysrq w/l dumps in the shipped log. What stays unreachable without hardware or an NVRAM record: the exact last
instruction of a hard SoC freeze before the network (the autopsy gives stage + last journal line).

## Files

| File | Where |
|---|---|
| `m5-crashlog` | Mac `/usr/local/sbin`: `autopsy [--write]`, `ship [--once]`, `status` |
| `m5-crashlog-recv` | Studio: `serve` (TCP 6667 shipper, UDP 6666 plain netconsole) and `status`; writes `/Volumes/m5pro/bench/crashlog/<date>-<boot8>.log`, reports in `reports/` |
| `files/etc/systemd/system/m5-crashlog-{autopsy,ship}.service`, `files/etc/systemd/journald.conf.d/10-m5-sync.conf`, `files/etc/m5-crashlog.conf.example` | units, drop-in, config (receiver list: Tailscale name first, LAN address second; never committed) |
| `install.sh [--dry-run] [--remove] [--no-ship]` | install/undo, keeps originals as `.before-m5-crashlog` |

Studio: `python3 m5-crashlog-recv serve` (macOS firewall may ask once to allow Python). Tailscale on the Studio listens on its tailnet address automatically (bind is all interfaces).

## Limits

- The shipper streams only what the kernel prints; with `loglevel=4` (quiet boot) debug lines are not in the ring. A hunt payload adds `ignore_loglevel`.
- A freeze before the network (kernel, initramfs, or until Wi-Fi associates) is never streamed; only the next boot's autopsy has it.
- The autopsy trusts the previous boot's journal; a boot that died before `systemd-journal-flush` leaves none (verdict UNKNOWN, stage byte still shown).
- Nothing here is installed or run on the Mac yet; the receiver path over Tailscale is untested end to end (loopback only).
