# n1-modes: N1 crash log, AirDrop retest kit, AP/hotspot feasibility (2026-11-24)

Branch `j716s-n1-modes` (worktree /Volumes/m5pro/wt/n1-modes) = `j716s-n1-recover` (98adc1d97e25) + the AWDL/crash-log
commit from airdrop-7 (cherry-pick of c3609473117a) + the WDMA crash-log commit. Tools here: `dis.sh` (control.dis without
the logging boilerplate), `tools/peek.py` (bytes at a Mach-O vm address). AP findings: `ap-feasibility.md`.

## 1. Where the N1 leaves its crash record (evidence)

Sources: macOS 27.3 26C5035r DriverKit, CentauriControl.framework (otool in /Volumes/m5pro/bench/airdrop/control.dis),
CentauriAlpha.framework (Wi-Fi subsystem), and one read-only look at the running MacBook's config space.

- Per-subsystem crash-log TABLE in N1 memory, named by function 0's config space
  (`CentauriControl::GetCrashlogTableInfo` 0x1804dcbc4: subsystem 0 -> 0xf94/0xf98, 1 -> 0xf9c/0xfa0, 2 -> 0xfa4/0xfa8).
  Live J716s, firmware running (dd of /sys/bus/pci/devices/0000:01:00.0/config, 2026-11-24 05:30):
  `0xf94 4acfd000 0xf98 20 | 0xf9c 4ad8c000 0xfa0 74 | 0xfa4 4ad84000 0xfa8 50 | 0xfb0 0` (SART off).
  The tables are there with the firmware healthy, so they can be read at Wi-Fi bring-up and never after a halt.
- Table format (`PrintCrashlogInfo` strings, `ProcessCrashlogTable` 0x1804ce638, `ValidateReceivedCrashlogTable`):
  le64 magic 0x1512ae10, le32 version @8, le32 numberOfLogs @0xc, header 0x14; items of 0xc bytes {le32 address, le32 length,
  le32 id}; size must be 0x14 + n*0xc, n <= the subsystem's core count, size <= 0x400, item length < 0x80000.
  Core counts (CentauriChipDiagnosticsT2026::init, const 0x18058a380): CTRL 1, Wi-Fi 8, BT 5 = exactly 0x20/0x74/0x50.
- Item ids -> core (getCrashlogCPUString table 0x1810e99d8): 0 CTRL, 1 COEX, 2 BTMAIN, 3 BTS, 4 BT2G, 5 BT5G, 6 BTLPS, 7 WFTX,
  8 WFRX, 9 WFMAIN, 10 WFSC, 11 WFL2G, 12 WFL5G, 13 WFP5G, 14 WFP2G (macOS names the files Crashlog.<core>.bin).
- Each core's log (`CentauriSubsystem::ExtractCrashlogReason(OSData)` in CentauriAlpha): le32 'EHLC' 0x434c4845, le32 size @8
  (>= 0x51), sections from 0x20 {le32 tag, le32, le32 version, le32 size}; tag 'Cstr' 0x43737472 version 0x101 with bit 0 of
  byte 0x10 = the crash string at 0x14 (size-0x15 bytes). macOS joins them with '-' and logs `Crashlog Reason: "%s"`.

## 2. How macOS reads it: N1-side DMA (WDMA), not BAR4

- `CentauriControl::Start` (0x1804d6804): `IOParseBootArgNumber("centauri-crashlog-coredump-via-mmio")` picks
  CentauriControlDiagnosticControllerMMIO (BAR4 reads, `MemoryReadBAR4`) ONLY with that boot-arg; otherwise
  CentauriControlDiagnosticControllerWDMA. The BAR4 path the airdrop-7 kernel used is macOS's debug fallback.
- WDMA: the host builds 32-byte nodes in a host buffer (IOBufferMemoryDescriptor, one segment, < 32 MB; bus address
  + 0x1_0000_0000 = the N1's view of host memory, `CreateWDMABuffer` 0x1804cf77c, +4 GiB at 0x1804cf90c). Node {src lo, src hi8, dst lo, dst hi8,
  control, link, 0, 0} (`FillWDMANode` 0x1804d02ac, `PrepareNode`): control 0x50a | (len-1)<<16 (<= 64 KiB, `WriteToChain`
  splits there), link 0x1b5900 | (index of the next node in 16-byte units within the 4 KiB page); 0x1b5800 = end.
  Watermark nodes copy an 8-byte pattern host->host (0xa5a5a5a5_5a5a5a5a chain start, 0xa5a5a5a5_5a5a0000|n per run).
  Chain-link nodes DMA the next page address into 0x4b372080 (= getWdmaLinkedListLowAddress, BAR0 0x2080 seen from the N1).
- Registers, function 0 BAR0 (`StartWDMAConfig` 0x1804d1470, `ClearWDMA`, `ForceAbortWDMA`, `ForceClearWDMAErrors`,
  `ClearWDMAIntr`, `CheckWDMAStatus`): 0x2000 run=1 / abort=0x10000, 0x2004 status, 0x2008 interrupt (0x10001), 0x200c errors
  (0x60 clears), 0x2050 0x10000, 0x2080/0x2084 chain page lo / hi8, 0x2200..0x2214 first node. macOS disables ASPM first
  (Linux runs this port with ASPM off already).
- Crash flow: one run copies the table (`CollectCrashlogForSubsystem` WDMA 0x1804d4580: chain-watermark, table copy,
  watermark, MSI node), the MSI or a 250 ms timer checks the watermarks, `ProcessCrashlogTable` then chains every item.
  `SendChipCrashFiq` (FIQ address 0x4a600c80 via a WDMA node) is for a chip that hangs without crashing: not used here.

## 3. What the airdrop-7 freeze teaches

- 11-24 04:33 the daily (no capture code) found stage 3 on command 0x9 and kept running 28 min: reading function 1's BAR
  + 8 after a halt is safe.
- airdrop-7 (13:13-13:14): the mirror's last sample read `stage 0x2 captured 0` at 13:13:59; then the whole machine froze
  (no kernel line, journal ends on an ACI 0xd reply), watchdog reset. So the halt itself was never seen. With aci_debug that
  kernel checked the stage on EVERY ring drain and, on stage 3, ran the capture at once, before logging anything: config space
  0xf94.., BAR0 0x8000 and offset 0, then up to 4 MB through BAR4. A halt right after 13:13:59 followed by that capture fits
  the silent freeze; the evidence does not prove it (a firmware/link fault that hangs the SoC by itself would look the same).
  Function 0's remove path already records that config accesses hang the SoC when the N1 is not in a good state. The new
  code does no CPU read of the N1 beyond the stage register the daily already reads safely: config space only at Wi-Fi
  bring-up, at the halt only posted BAR0 writes and reads of host memory. If airdrop-8 still freezes, the next split is
  `apple_centauri_t6050.crashlog_wdma=0` (no WDMA writes; the n1-recover reset still runs).

## 4. Implementation (commit on j716s-n1-modes)

`drivers/net/wireless/apple/centauri/t6050/centauri_crashlog.c` + hooks:
- Wi-Fi register -> `centauri_t6050_crashlog_start()` (reads the three table pointers, healthy N1).
- `centauri_t6050_firmware_lost()` (n1-recover's halt report) -> `centauri_t6050_crashlog_halt()` queues the copy BEFORE the
  reset is queued; Wi-Fi unregister (the reset's teardown, remove, sleep) -> `centauri_t6050_crashlog_stop()` waits for it.
- Two WDMA runs (tables, then every item, <= 126 nodes, 8 MB cap), completion by polling host-memory watermarks (1 s / 3 s);
  on a timeout the DMA buffer is kept mapped (the engine's state is never read back).
- Kernel log: `N1 <subsystem> <core> crash log: "<reason>"` per core with an 'EHLC' log, then `N1 crash logs taken (...)`.
- debugfs `centauri/halt_info`, `halt_crashlog` (records le32 addr, le32 len, bytes: same format n1-crashlog.py reads),
  `halt_scratch`; kept through the N1 reset. `centauri/crashlog_collect` (0200): a copy now, from a running N1 (test).
- `apple_centauri_t6050.crashlog_wdma=0` turns the DMA off (scratch copy and log only).
- Removed from the airdrop-7 commit: the BAR4/config capture, debugfs halt_check (it read the stage and captured on read).

## Unverified

- The whole WDMA path is built from the disassembly and has never run on Linux: the hi8/+4 GiB host-address rule, the
  link-index encoding and the 0x2050 value are read from macOS code, not tested. `crashlog_collect` on a healthy N1 is
  the first test (airdrop-8 preflight).
- Whether DMA from function 0 to the IOVA works for the WDMA engine (DART stream of function 0 = SID 1, the same as the
  ROM boot's descriptor DMA, so likely).
- Whether the Wi-Fi items are 'EHLC' logs after an AWDL halt or after the idle halt (both are "stage 3"; a firmware that
  halts without its trap handler may leave nothing).
