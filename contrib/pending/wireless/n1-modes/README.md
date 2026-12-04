# n1-modes

The N1's other Wi-Fi modes on the J716s: AirDrop (AWDL), Personal Hotspot (AP), and first the firmware's crash log, which both
need (and which explains the idle Wi-Fi halts).

- Scope: `t6050`. Status: experimental (built, not booted). Upstream: aurora-silicon/linux centauri (later).
- Kernel branch `j716s-n1-modes` on `j716s-n1-recover`: the crash logs come from the N1's own diagnostics DMA (WDMA) into host
  memory, as macOS 27.3 does; the CPU never reads the halted N1 (the BAR4 capture, the likely cause of the airdrop-7 freeze, is gone).
  Kernel log `N1 Wi-Fi <core> crash log: "<reason>"`; debugfs `centauri/halt_info`, `halt_crashlog`, `halt_scratch`
  (decode with `contrib/omarchy-mac/airdrop/n1-crashlog.py`), `centauri/crashlog_collect` to test on a running N1.
- `crashlog.md`: where the N1 keeps its crash record, its format, the WDMA node/register layout, what airdrop-7 taught.
- `airdrop-8-run.sh`: the AirDrop retest from the Studio (preflight of the crash-log DMA on a healthy N1, then AWDL with the
  kernel log streamed live; nothing polls the N1). Request: `/Volumes/m5pro/bench/requests/airdrop-8.md`.
- `ap-feasibility.md`: AP is ACI interface 4 (Configure/Start/Stop + TLV 0xf708 + credential TLV 0x139), the firmware runs the
  whole authenticator; the per-interface data rings are the open part (same gap as AWDL data).
- AP first light: the kernel's ACI probe now reaches interface 4 (commit "let the ACI probe reach the soft AP interface");
  `ap-probe.py` builds and checks macOS's Start payload (`build` runs anywhere) and sends configure/start/stop/status/stations/
  kick on the Mac; `ap-1-run.sh` runs an open and a WPA3-SAE first-light test from the Studio. Request:
  `/Volumes/m5pro/bench/requests/ap-1.md`. The AP data path (cfg80211 start_ap, rings) is not written yet.
- Undo: none on the Mac; the test boot file self-reverts.
