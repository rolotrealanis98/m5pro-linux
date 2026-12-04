# power10: CPU idle, DRAM/fabric votes, PMGR domains, GPU recovery (J716s, phase 1)

2026-11-24. Kernel branch `j716s-power10` (worktree `/Volumes/m5pro/wt/power10`) on `j716s-ane2293` (the daily,
`7.3.0-g0c6bb36ed14a`). Nothing pushed. The attended request is `bench/requests/power10-1.md`. Tags: [measured] read-only on
the running daily today, [ADT] the J716s runtime ADT, [code] read from the tree, [inferred].

## 1. CPU idle beyond WFI

- Idle parking runs on the daily [measured]: after 35 min uptime policy0 had 476k parks, 503 s parked (about 24 % of the
  time), policy6 98k / 150 s, policy12 147k / 176 s. The skip reason that dominates is `awake` (another CPU of the cluster
  still running). `kernel.sched_util_clamp_min_rt_default = 128` is set (the speakerguardd RT-tick fix from low-power).
  The ledger's "parking never ran until low-power-5 (queued, not booted)" is stale: low-power-5 booted on 2026-11-16 and
  the daily has carried parking since.
- Governor: `menu`. States: WFI (1/1 us), WFI-park (exit 50 us, target 1000 us). Usage after 35 min on cpu0: WFI 1.54 M
  entries / 614 s, WFI-park 0.84 M / 1345 s.
- Cores power-gate in WFI by themselves [measured, `p10-psread.py`]: each core's PMGR power state reads actual 0 (target
  0, hardware-managed) in about 95 % of samples, actual 0xf only while it runs.
- Clusters do power down by themselves, sometimes [measured]: with all six cores of a cluster gated, the cluster power
  manager (mcpm0 / mcpm1 / pcpm, PMGR +0x90/+0x98/+0xa0) read actual 0 in 20-26 % of those samples (mc0 198/749,
  mc1 154/697 and 134/608, pc 160/698; 1000 samples at 5 ms each). So the hardware already does cluster power-down on
  M4+; the OS lever is how long all six cores stay idle together, not a new idle state. The ADT agrees:
  `/arm-io/pmgr` `acc-cluster-power-gating = 1`, `soc-cluster-power-gating = 46`, `cpu-power-gate-latency-us = 50000`;
  each CPU's `function-cpu_idle` points at pmgr ("cpuI", XNU's idle hook) [ADT].
- No OS-entered deeper state exists without a monitor: CYC_OVRD is locked from M4 (cpuidle-apple comment), aura's PSCI
  CPU_SUSPEND on T8142 is a WFI retention state at EL2 (no deeper), and the CPM windows (`cpm-impl-reg`) hang the bus on
  the two offsets tried before (+0x20020, +0x40f8; m5pro-linux-re findings/power/cpufreq) [code/ADT].
- What macOS adds is unknown: its `cpuI` hook may program a cluster power-gating hint. The way to find out is aura's
  SPTM-virt tracer, which already traces the guest's `cpu-impl`, `acc-impl` and `cpm-impl` windows for S2R
  (`aura/src/sptm_virt_s2r_soc.c`): trace macOS idling and look for writes there. XL, separate project.
- Built: `cpuidle_apple.park_residency_us` (runtime, default 1000 us): to measure whether parking for shorter gaps raises
  the cluster-down share and lowers power (M2 analog: CPU PD residency 10 ms -> 100 us gave -250 mW idle P-cluster).

## 2. DRAM/fabric DVFS (PMC/CLPC votes)

- The PMC already drives on the daily [measured]: apple-pmc status `static agents: 0xa`, rail0/rail1 enable `0x0000000a`
  (saved 0), agent1 (CLPC) floor 0x26 honoured 0x26; CLPC `dcs: rail 0 state 6 enabled 1`, `update errors: 0`, 186k
  samples. That is the old T3 pass line: the ledger's "observe mode, T3 attended" is stale (aurora #1324's T6050 PMC,
  in the daily's base, writes).
- Not yet measured: what the votes are worth (bandwidth and power per DCS state) and whether boost states are granted (T4).
- Built: aurora branch `satchlj/pmc-dcs-vote-pending` `36f71e498530` "pmc: wait out pending votes on DCS writes" (T6050 has the pending word;
  the AP's DCS vote bypassed the poll); `#cooling-cells` on the J716s PMC so the DCS limit appears as cooling device
  `pmc-dcs` (state 0 = as today, 6 = DCS pinned to its lowest state, CLPC agent off the rail): a runtime A-B-A knob.
- Also built: #3004 ported (T6050 CLPC table gets the ANE floor DCS 6 / fabric 2; without it the CLPC ignored the H17
  driver's busy reports), and #3010 cherry-picked (Apple CPU PMU counters frozen across WFI while perf events are
  active: M4+ cores keep counting cycles in WFI, which skews any perf-based idle measurement).
- Not taken: #3009 (T8142 only), branch `satchlj/j775c-clpc-cpu-floor-20261120` (a DT-driven busy-CPU floor, tuned on
  the J775c; needs a J716s sweep first, can follow the pmc-aba numbers).
- Not taken: aurora #2056/#2784/#2846 (High Power mode to the SMC; conflicts in clpc.c with our GPU-floor commits,
  j716s-power1 has an older resolved port) and #2816 (Low Power mode ceiling: the power-saver cap, another bundle).

## 3. PMGR power domains

- ADT: 661 PMGR devices, 301 with a power-state register, 360 clock gates or virtual. The base tree describes 129 of
  the 301 (152 pwrstate nodes; 23 nodes do not match an ADT power state, see below).
- `t6050-pmgr-adt.dtsi` (generated, `pmgr/adt2pmgr-power10.py`): the other 144, all disabled. Review
  (`pmgr/pmgr-review.csv`): 86 ADT-critical, 29 off at handover, 14 coprocessor/display-pipe/fabric, 15 left on with
  no Linux user (11 I/O, 4 unknown function); plus 21 CPU-complex and 7 SMC-I2C entries left out on purpose.
- Gain expectation: small. The I/O blocks that can be gated safely (SPI, I2C, UART) are clock domains of a few mW each
  at most [inferred]. The large on-but-unused blocks are owned elsewhere: the four dispext pipes (on at handover, external
  display agents), ATC0 (gadget tether / atc0-host work), ANE (driver active), ISP-sys, DCP (sleep10).
- Base tree finding: 23 pwrstate nodes sit where the J716s ADT has no power state, 8 of them enabled: `fab0-piogw`
  (pmgr0 +0x1d8), `fab1-piogw` (pmgr4 +0x1a0) and `isp_cpu/fe/dprx/secure/be/clr` (pmgr1 +0x3b0..+0x3f0, from
  t6050-j716c-isp.dtsi). The ADT marks FAB0_PIOGW, FAB1_PIOGW and the ISP sub-domains `no_ps` (and has no ISP_DPRX at
  all), so Linux drives registers this SKU's ADT does not list as power states. Not changed here (camera and fabric
  owners); worth a check against a fresh ADT dump: the one used is the 2026-11-14 runtime fixture.
- Built: `apple,gate-test` in pmgr-pwrstate (runtime gate/raise through genpd, test trees only) and the test tree
  `t6050-j716s-power10-pmgr.dtb` arming 18 unused I/O domains.

## 4. GPU recovery

Two ways a GPU fault takes the desktop down today: the restart-storm limit (the eighth firmware restart or watchdog
expiry in 30 s stops the GPU for every client, the compositor included, and one client's hung or spinning work could
reach it alone), and reason-5 recoveries ("DSF pause timeout": 3 in a 3 s burst at the macOS bound of 150 us under the
mixed load, 0 at 2000 us, one run each on 2026-11-08; the daily carries `aurora.m5_pause_timeout_us=2000`).

- Taken: #2052 (4 commits: render slots whose pair cannot be reused never go to another client; compute that lost its
  stamp retires instead of failing its client) and #2500 (3 commits: the storm limit counts only what settling did
  not end, so a client's own hangs cost that client, not the device).
- Built, off by default: `aurora.m5_compute_kick_order` (1 = macOS's compute kick order: host-port transaction with core
  gating held, then the doorbell; runtime switch `/sys/class/drm/card0/device/compute_kick_order`; the kick-order half of
  #2066, same registers as its `submit_m5_work_held`) and `aurora.m5_kick_log` (last 16 host-port writes and doorbells
  printed at each recovery, with whether the firmware record is new or left over).
- Not taken: #2066 whole and #2073 (the wake halves are deep sleep); #2579 and #2468 (G13 paths, the J716s runs g17/);
  #2081 (soft-fault uAPI bit, Mesa acts on it); #2734 (G17P only); the open M5 submission-performance PRs #2947, #2955,
  #2967, #2969, #2981, #3023-#3025 (not recovery, and they change the kick path the reason-5 test measures); #2980
  (mailbox latency); #3015, #3016, #3021 (hardening, next GPU rebase); #3022 (T6041 DTS).
- Host tests: all 19 `tools/asahi/g17-*.py` pass on power10 and on power10a (2026-11-24).

## Files

- `p10-measure.sh` (attended runs: info, cpm, idle-aba, pmc-aba, boost, pmgr), `p10-psread.py` (read-only cluster
  power-down sampler), `mk-power10.py` (packer: the daily f42d76ae's quiet ingredients, test form).
- `pmgr/`: generator, review CSV and summary.
