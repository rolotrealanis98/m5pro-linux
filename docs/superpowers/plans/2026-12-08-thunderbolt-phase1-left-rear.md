# Thunderbolt phase 1: port-controller fixes and the left-rear port, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every J716s USB-C port survives a Thunderbolt attach without a manual rebind or replug, and the left-rear
port (ATC0) gets USB 2/3 host, PD and a USB4/Thunderbolt router that trains to the M5 Ultra, booted attended with a
Thunderbolt recovery link in the initramfs.

**Architecture:** Kernel changes on a branch from the daily (`wip/j716s-awdl-daily4`): two SN201202x/CD321x driver
fixes found in the phase 0 spike, a liquid-detection restart, and a J716s DT variant that includes main's
`t6050-atc0-enable.dtsi` instead of the USB tether. aura (the loader) exports port 0's PHY tunables when the DT enables
that PHY. A new initramfs (v8) brings up `thunderbolt0` (and USB Ethernet) as the recovery link that replaces the
tether gadget.

**Tech Stack:** Linux 7.3 (tipd: `drivers/usb/typec/tipd/`, KUnit), Apple DT (`arch/arm64/boot/dts/apple/`), aura
(C, libfdt), busybox initramfs built by Python (`contrib/pending/fast-boot/`), bench tooling on the Mac Studio.

**Spec:** `/Volumes/m5pro/wt/m5pro-linux-thunderbolt/docs/superpowers/specs/2026-12-08-thunderbolt-all-ports-design.md`
(phases 0-1). Phase 0 record: `/Volumes/m5pro/bench/requests/tbnet-0-spike.md`. Phases 2-4 get their own plans.

## Global Constraints

- Kernel worktree `/Volumes/m5pro/wt/j716s-tb-ports`, branch `wip/j716s-tb-ports`, from `wip/j716s-awdl-daily4`
  (`4b9e696e7514`). aura worktree `/Volumes/m5pro/wt/aura-atc0`, branch `j716s-atc0-host`, from `j716s-next10-hdmi`
  (`856aa0ad`, the daily's loader `next10-hdmi-silent-nh`).
- One kernel container at a time: `kbuild-submit NAME lockf /Volumes/m5pro/bench/.build-lock <cmd>` (20 CPU / 64 GB).
- KUnit: `kbuild-submit tbports-kunit lockf /Volumes/m5pro/bench/.build-lock env MODE=kunit WT=j716s-tb-ports
  TAG=tbports-kunit KUNITCONFIG=/Volumes/m5pro/bench/newprs-20261126/tipd.kunitconfig bash
  /Volumes/m5pro/bench/newprs-20261126/build.sh`; log `/Volumes/m5pro/bench/newprs-20261126/tbports-kunit/kunit.log`.
  Passing means `kunit-rc=0`, 0 failed, and every new case listed `ok`.
- Every MacBook boot is attended (owner at the desk), a selftest image (`m5.selftest=1`, `watchdog.open_timeout=300`)
  packed with `contrib/pending/fast-boot/mk-fast-boot.py` (`FASTBOOT_PROFILE=polish`, the daily's
  `FASTBOOT_EXTRA=" aurora.m5_thermal_governor=5 appledrm.j716s_deep_sleep=1"`), installed with
  `/Volumes/m5pro/bench/requests/run-boot.sh BIN SHA MODULES RELEASE` while holding
  `/Volumes/m5pro/bench/airdrop/integration/MBP-LOCK`. `boot.bin.prev` stays the promoted daily
  (`daily-20261207-3182802a.bin`). Nothing is promoted in this plan.
- MacBook shell: `/Volumes/m5pro/bench/airdrop/airplay23-20261207/mbp.sh '<cmd>'`. The Ultra: `ssh m5`, pings,
  `iperf3` from a temp dir deleted afterwards, and read-only state only.
- Addresses: MacBook `172.31.99.7/24`, Ultra `172.31.99.6`, M2 Studio `172.31.99.5`.
- Run folder `/Volumes/m5pro/bench/tbnet-<YYYYMMDD>/` (one per day). Records `/Volumes/m5pro/bench/requests/tbnet-1-*.md`.
- Kernel prose follows the tree's style: plain full-sentence comments, `dev_*` messages that say what happened.
- aura policy (`/Volumes/m5pro/aura/AGENTS.md`): tested on the hardware it affects; E2E over unit tests; for code tested
  in isolation, write down the ways it can fail first.
- The daily's DTB must behave exactly as today with the new aura and the new kernel.
- Commits end with the session's `Co-Authored-By` / `Claude-Session` trailers.

## Review Focus

1. **A controller that never confirms a selection, even after a wakeup**: recovery stays bounded (3 selections, one
   sleep, two wakeups) and logs rate-limited, never a tight loop. Test: Task 1 `sn201202x_select_recover_gives_up_test`.
2. **A selection during the suspend-to-idle busy-wait (atomic)**: never sends SLEEP/WAKEUP or sleeps. Test: Task 1
   `sn201202x_select_recover_atomic_test`.
3. **Liquid really present while a measurement is stuck**: a restart never enables a wet port. Test: Task 4
   `sn201202x_ldcm_restart_then_liquid_test`.
4. **The daily DTB under the new aura** (port 0 disabled): the exported DT is unchanged. Test: Task 8 boot 1 compares
   `/sys/firmware/fdt` with the daily's.
5. **The Ultra already plugged into the left-rear at boot** (the inherited boot-port connection): the port comes up
   without a replug. Test: Task 8 boot 2 starts with the cable in.

---

### Task 1: SN201202x: wake a controller that stops confirming register selections

The spike's wedge: after an SPMI parity error at attach, the controller confirmed no selection (reg 0 stayed 0x74),
and the driver's recovery never woke it; a rebind, which sends SLEEP then WAKEUP (`spike0-trace3.txt`, opcodes 17,
19), revived it. Fix at the transport, so every caller (events, setup recovery, LDCM) gets it.

**Files:**
- Modify: `drivers/usb/typec/tipd/spmi.c` (`sn201202x_select_reg`, ~line 50)
- Modify: `drivers/usb/typec/tipd/tps6598x.h` (KUnit-visible declarations, next to the existing sn201202x ones)
- Test: `drivers/usb/typec/tipd/sn201202x-pm-test.c`

**Interfaces:**
- Produces:
  ```c
  struct sn201202x_select_ops {
  	int (*select)(void *ctx, u8 reg); /* 0, -ETIMEDOUT if not confirmed, other -errno */
  	int (*wake)(void *ctx);
  	int (*sleep)(void *ctx);
  };
  enum sn201202x_select_recovery { SN201202X_SELECTED, SN201202X_SELECTED_AFTER_WAKE,
  				   SN201202X_SELECTED_AFTER_SLEEP_WAKE };
  VISIBLE_IF_KUNIT int sn201202x_select_recover(const struct sn201202x_select_ops *ops, void *ctx,
  					      u8 reg, bool atomic,
  					      enum sn201202x_select_recovery *how);
  ```
  Order: select; on -ETIMEDOUT and !atomic: wake, select; on -ETIMEDOUT again: sleep, wake, select. Any result other
  than -ETIMEDOUT returns at once. A failed wake/sleep still goes on to the next select.

- [ ] **Step 1: Write the failing tests** in `sn201202x-pm-test.c`, with a fake ops recording calls into a string
  (`'s'` select, `'w'` wake, `'z'` sleep) and a scripted array of select results:

  ```c
  /* confirmed at once: "s", ret 0, how SN201202X_SELECTED */
  static void sn201202x_select_recover_confirmed_test(struct kunit *test);
  /* -EIO first: "s", ret -EIO, no wake */
  static void sn201202x_select_recover_bus_error_test(struct kunit *test);
  /* -ETIMEDOUT, 0: "sws", ret 0, how SN201202X_SELECTED_AFTER_WAKE */
  static void sn201202x_select_recover_after_wake_test(struct kunit *test);
  /* -ETIMEDOUT, -ETIMEDOUT, 0: "swszws", ret 0, how SN201202X_SELECTED_AFTER_SLEEP_WAKE */
  static void sn201202x_select_recover_after_sleep_test(struct kunit *test);
  /* always -ETIMEDOUT: "swszws", ret -ETIMEDOUT (exactly 3 selects) */
  static void sn201202x_select_recover_gives_up_test(struct kunit *test);
  /* atomic, -ETIMEDOUT: "s", ret -ETIMEDOUT */
  static void sn201202x_select_recover_atomic_test(struct kunit *test);
  /* wake fails (-EIO), then 0: "sws", ret 0 */
  static void sn201202x_select_recover_wake_fails_test(struct kunit *test);
  ```
  Each asserts `KUNIT_EXPECT_STREQ(test, fake.calls, "...")`, the return value and `how` as listed. Add all seven to
  the suite's `KUNIT_CASE` list.

- [ ] **Step 2: Run KUnit; expect a build failure** (`sn201202x_select_recover` undeclared).

- [ ] **Step 3: Implement.** Rename today's `sn201202x_select_reg()` to `sn201202x_select_once()` unchanged; add
  `sn201202x_select_recover()`; the new `sn201202x_select_reg()` calls it with ops over `sn201202x_select_once()`,
  `sn201202x_wake(sn)` and `spmi_command_sleep(sdev)`, `atomic = sn->atomic`. After it returns:
  `SELECTED_AFTER_WAKE` / `_SLEEP_WAKE` → `dev_warn_ratelimited(dev, "register %#x selected only after a %s\n", reg,
  "wakeup" | "sleep and wakeup")`; a final -ETIMEDOUT → `dev_err_ratelimited(dev, "register %#x not selected, even
  after a sleep and wakeup\n", reg)`. Export with `EXPORT_SYMBOL_IF_KUNIT`.

- [ ] **Step 4: Run KUnit; expect pass** (all sn201202x-pm and cd321x suites, 0 failed).

- [ ] **Step 5: Commit**
  ```bash
  git add drivers/usb/typec/tipd/spmi.c drivers/usb/typec/tipd/tps6598x.h drivers/usb/typec/tipd/sn201202x-pm-test.c
  git commit -m "usb: typec: tipd: sn201202x: wake a controller that stops confirming register selections"
  ```

### Task 2: CD321x: redo the macOS attach sequence's USBw after a failed attach

In the spike, `cable attach: SSPS 0x0: -5` was followed by `USBw ... -1`; once the controller is reachable again the
setup recovery redoes S0 (it reads power state 2 and calls `set_s0`), but nothing redoes USBw.

**Files:**
- Modify: `drivers/usb/typec/tipd/core.c` (`struct cd321x`; `cd321x_macos_cable()` ~line 1630; `cd321x_check_setup()`
  ~line 2225)
- Test: `drivers/usb/typec/tipd/cd321x-irq-test.c`

**Interfaces:**
- Produces: `bool macos_attach_failed` in `struct cd321x`; `cd321x_check_setup()` made `VISIBLE_IF_KUNIT` +
  `EXPORT_SYMBOL_IF_KUNIT`, declared where `cd321x_cold_reset()` is.
- Rule: `cd321x_macos_cable()` sets `macos_attach_failed = attached && ret`. In `cd321x_check_setup()`, a setup run
  that returns `>= 0` with `macos_attach_failed` set sets `macos_usbw_due = true` and clears `macos_attach_failed`.

- [ ] **Step 1: Write the failing test** `cd321x_setup_rearms_failed_macos_attach_test`, in the harness of
  `cd321x_cold_reset_after_setup_gave_up_test`: `t->ctrl.power_state = 2`, `t->cd.macos_attach_failed = true`,
  `t->cd.pm.setup_pending = true`, `setup_attempts_left = CD321X_RESUME_ATTEMPTS`; under `t->cd.tps.lock` call
  `cd321x_check_setup(&t->cd, 0)`; `cancel_delayed_work_sync(&t->cd.resume_work)`. Expect: return 0,
  `t->ctrl.power_state == 0`, `t->cd.macos_usbw_due`, `!t->cd.macos_attach_failed`. Second case
  `cd321x_setup_failed_keeps_macos_attach_test`: `t->ctrl.failing_status_reads` large enough that the run fails →
  `macos_attach_failed` still set, `macos_usbw_due` false. Add both as `KUNIT_CASE_SLOW`.
- [ ] **Step 2: Run KUnit; expect a build failure** (no `macos_attach_failed`).
- [ ] **Step 3: Implement** the rule above.
- [ ] **Step 4: Run KUnit; expect pass.**
- [ ] **Step 5: Commit** `usb: typec: tipd: cd321x: send USBw again once a controller that failed the attach sequence is set up`.

### Task 3: Test kernel A on the hardware: the two fixes, and find what unsticks liquid detection

**Files:**
- Create: `/Volumes/m5pro/bench/pr-verify/kbuild-j716s-tb-ports-a/build-tb-ports.sh` (copy of
  `kbuild-j716s-awdl-daily4/build-awdl-daily4.sh` with `WT=j716s-tb-ports`, the same `config`)
- Create: `/Volumes/m5pro/bench/requests/tbnet-1-fixes.md`

- [ ] **Step 1: Build** with `kbuild-submit tbports-a lockf /Volumes/m5pro/bench/.build-lock bash .../build-tb-ports.sh`.
  Expected: BUILD OK, `config-vs-daily.diff` empty, `t6050-j716s-hdmi.dtb` byte-identical to the daily's
  (`kbuild-j716s-awdl-daily4-hdmidtb/t6050-j716s-next.dtb`, sha `89e48ccf…`). Make `kbuild-j716s-tb-ports-a-hdmidtb/`
  with hard links as the daily's `-hdmidtb` folder does.
- [ ] **Step 2: Pack and boot** (selftest, daily's aura and initramfs v7, HDMI DTB). Expected: up in ~55 s, primary
  slot, `uname -r` = the new release; left-front dock, right port, HDMI, Wi-Fi as on the daily.
- [ ] **Step 3: Replug run for the wedge fix.** The parity error cannot be forced, so: with the Ultra cable in the
  right port, 20 replugs (owner), tipd dyndbg on; record each attach's `cable attach:` lines and any
  `selected only after a` / `not selected` line. Expected: 20/20 links up (`thunderbolt 1-1: new host found`), no
  `recovery exhausted`. A `selected only after` line is the fix meeting a real wedge: keep its trace. Then one
  deliberate check that a wakeup revives a controller put to sleep behind the driver's back: with nothing plugged into
  the right port, `echo on > /sys/bus/spmi/devices/2-0c/power/control`, send SPMI SLEEP with the debugfs command file
  if it offers one (`debugfs.c`), else skip; read `regs` 0x1a: expected a `selected only after a wakeup` line and a
  normal value.
- [ ] **Step 4: Reproduce stuck liquid detection.** With the Ultra linked on the right port: `echo 2-0c >
  .../unbind; sleep 2; echo 2-0c > .../bind`, up to 5 times. Stuck = `regs` 0x74 byte 1 bits 3:1 non-zero for 30 s and
  `contaminant` `unknown`. Record how many of 5 stick.
- [ ] **Step 5: Try the unstick candidates** on a stuck port, through `/sys/kernel/debug/usb/tipd/2-0c/command`
  (format in `drivers/usb/typec/tipd/debugfs.c`), in order, each on a fresh reproduction, 3 tries each:
  A. SSPS 0x02 then SSPS 0x00 (the replug's power-state pair);
  B. register 0x50 = `00 20` + 62 zeros, SSPS 0x02, SSPS 0x00, USBw 0x00 (macOS's whole detach + attach);
  C. LDCM mitigation on, 1 s, off.
  Success = LDCM idle with a dry result within 10 s and the Thunderbolt link up (or retrained) within 10 s, 3 of 3.
  The first candidate that succeeds is the restart body for Task 4. If Step 4 never sticks in 5 tries, use B (the
  observed cure).
- [ ] **Step 6: Record** the results, traces and the chosen candidate in `tbnet-1-fixes.md`.

### Task 4: SN201202x: restart a stuck liquid measurement before holding the port mitigated

**Files:**
- Modify: `drivers/usb/typec/tipd/spmi.c` (`struct sn201202x_ldcm_ops`, `sn201202x_ldcm_update_state()` `default:`
  overdue branch ~line 690, the ops table ~line 750)
- Test: `drivers/usb/typec/tipd/sn201202x-pm-test.c`

**Interfaces:**
- Produces: `int (*restart)(void *ctx);` in `struct sn201202x_ldcm_ops`. Returns 0 when sent, `-EALREADY` when this
  stuck episode already had its restart, other -errno on a failed command. The episode flag (`sn->ldcm_restarted`)
  clears when a result is read, at `invalidate`, and at reset. A sent restart puts the measurement wait back to its
  probe state, so the next overrun goes through `rerun` once more before a hold. The body is Task 3's candidate.
- `default:` branch becomes: `ret = ops->restart(ctx); if (!ret) return -EINPROGRESS; if (ret != -EALREADY) return
  ret;` then the existing hold.

- [ ] **Step 1: Write the failing tests** with the suite's existing fake LDCM ops plus a scripted `restart`:
  - `sn201202x_ldcm_overdue_twice_restarts_test`: overdue 2, restart 0 → `-EINPROGRESS`, no `set_mitigation`, no
    `publish`, restart called once.
  - `sn201202x_ldcm_restart_then_dry_test`: after that, read dry → mitigation off, `publish(NONE)`, returns 0.
  - `sn201202x_ldcm_restart_then_liquid_test`: after that, read liquid → mitigation on, `publish(LIQUID)`.
  - `sn201202x_ldcm_restart_done_holds_test`: overdue 2, restart `-EALREADY` → today's hold: mitigation on, `held(true)`,
    `publish(UNKNOWN)`, `-EAGAIN`.
  - `sn201202x_ldcm_restart_failure_retried_test`: restart `-EIO` → returns `-EIO`, no mitigation, no hold.
  Update `sn201202x_ldcm_overdue_twice_holds_test` (and any other case reaching the `default:` branch) so its fake
  restart returns `-EALREADY`.
- [ ] **Step 2: Run KUnit; expect a build failure** (no `restart` member).
- [ ] **Step 3: Implement** the op, the episode flag, the wait reset and the branch.
- [ ] **Step 4: Run KUnit; expect pass.**
- [ ] **Step 5: Commit** `usb: typec: tipd: sn201202x: restart a stuck liquid measurement before holding the port`.

### Task 5: Initramfs v8: the Thunderbolt and USB Ethernet recovery link

**Files:**
- Create: `contrib/pending/fast-boot/mk-initramfs-v8.py` (v7 → v8 for one kernel release)
- Modify: `contrib/pending/fast-boot/NOTES.md` (a v8 section)

**Interfaces:**
- Produces: `mk-initramfs-v8.py --base initramfs-ftab-wdt2-fsck-v7.cpio.gz --modules MODULES.tar.zst --out
  /Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v8-<release>.cpio.gz`. It adds
  `lib/modules/<release>/` with `thunderbolt.ko`, `thunderbolt_apple.ko`, `thunderbolt_net.ko` and the closure of their
  `.modinfo` `depends=` entries, a `/usr/sbin/m5-recovery-net` script, and changes `init` only to start it.
- `m5-recovery-net` (busybox sh), started in the background right after dropbear: if `uname -r` matches the modules,
  `insmod` them in dependency order; for 30 s, give every `thunderbolt*` interface `172.31.99.7/24` and link up, and
  run `udhcpc -b -q -i IF` on every interface whose driver is `r8152` (built in); log each step to `/dev/kmsg` as
  `<5>m5-recovery-net: ...`. `init` kills it and flushes those addresses (`ip addr flush dev IF`) just before
  `switch_root`, next to `killall dropbear`. A failing `usb-gadget-net` stops nothing (check the v7 `qrun` line).

- [ ] **Step 1: Write down the failure modes** in NOTES.md before coding (release mismatch, missing module, insmod
  failure, no partner, interface name other than `thunderbolt0`, address left after switch_root, delay to a normal
  boot). Each must end with init carrying on unchanged.
- [ ] **Step 2: Implement** the builder and script; build v8 for `7.3.0-g4b9e696e7514` (the daily) and for kernel A.
- [ ] **Step 3: Check the image:** `gzip -dc ... | cpio -t` lists the three modules and the script; `init` differs
  from v7 only by the start and the kill/flush lines (`diff`).
- [ ] **Step 4: E2E, normal boot:** daily kernel + daily DTB + v8, selftest, Ultra on the right port. Expected: boot
  time within 2 s of the daily's, `m5-recovery-net` kmsg lines, no `172.31.99.7` left on `thunderbolt0` after boot.
- [ ] **Step 5: E2E, no root:** same with `FASTBOOT_EXTRA` adding `m5.root=PARTUUID=00000000-0000-0000-0000-000000000000
  m5.wdt_diag=180`. From the Ultra: `ping -c 5 172.31.99.7` answers and `nc -z -G 3 172.31.99.7 22` succeeds; the
  machine resets at ~3.5 min and stage 1 falls back. Expected afterwards: the daily is up again.
- [ ] **Step 6: Commit** in this worktree (`fast-boot: initramfs v8 with a Thunderbolt and USB Ethernet recovery
  link`) and record both boots in `tbnet-1-fixes.md`.

### Task 6: J716s DT variant with the left-rear port as a host, and its inherited connection

**Files:**
- Modify: `arch/arm64/boot/dts/apple/t6050-j716s.dts` (tether block ~1186-1226; ATC0 include at 715; port table
  comment at 304)
- Create: `arch/arm64/boot/dts/apple/t6050-j716s-hdmi-atc0.dts`
- Modify: `arch/arm64/boot/dts/apple/Makefile` (after `t6050-j716s-hdmi.dtb`)
- Modify: `drivers/usb/typec/tipd/core.c` (`cd321x_inherited_boards[]`), `Documentation/devicetree/bindings/usb/apple,sn201202x.yaml`
- Test: `drivers/usb/typec/tipd/tipd-key-test.c`

**Interfaces:**
- `t6050-j716s-hdmi-atc0.dts` = `#define T6050_J716S_ATC0_HOST` + `#include "t6050-j716s-hdmi.dts"`.
- Under `T6050_J716S_ATC0_HOST`, `t6050-j716s.dts`: includes `t6050-atc0-enable.dtsi` after `t6050-atc0.dtsi`; drops
  the tether block (`#ifndef`); sets `&atc0_phy` `apple,tunable-lane0/1-rx-top-cio = <0x35c 0xe00 0x0>` (as `&atc1_phy`
  at line 440); adds `apple,reset-inherited-usb2-connection` to `&hpm0`.
- tipd: `{ .compatible = "apple,j716s", .key = { '6', '1', '7', 'J' }, .best_effort = true }` (re-port of
  `88f258fef640` on `j716s-atc0-host`), with its comment and binding line.

- [ ] **Step 1: Write the failing test** in `tipd-key-test.c`, mirroring its J716c case: the `apple,j716s` board key
  is `"617J"` and best effort.
- [ ] **Step 2: Run KUnit; expect the new case to fail.**
- [ ] **Step 3: Implement** the tipd entry and the DT variant.
- [ ] **Step 4: Run KUnit; expect pass.** Build the DTBs (`MODE=dtb`) and run the dtcheck mode of
  `/Volumes/m5pro/bench/newprs-20261126/build.sh` on the branch: no new warnings.
- [ ] **Step 5: Diff the resolved trees:** `dtc -I dtb -O dts` of `t6050-j716s-hdmi.dtb` (new build; must still equal
  the daily's) vs `t6050-j716s-hdmi-atc0.dtb`. Every difference must be an ATC0 node (atc0 PHY, power states,
  `usb_drd0`, its DARTs, `hpm0`, `acio0` + NHI + DART, `apciec0`, the DP crossbar/tunnel) or `pinctrl_aop`. `hpm0`
  must carry every property `hpm2` has apart from reg, port number and parents. `pinctrl_aop` must leave pin 77 usable
  and not hide anything the daily DTB used. Write the diff summary into `tbnet-1-fixes.md`.
- [ ] **Step 6: Commit** two commits: `usb: typec: tipd: renegotiate the J716s's inherited boot-port connection`
  and `arm64: dts: apple: j716s: add a variant with the left-back port (ATC0) as a host`.

### Task 7: aura: export port 0's PHY tunables when the DT enables that PHY

**Files:**
- Modify: `src/kboot_atc.c` (`t6050_setup_atc()` ~line 1184), `src/main.c` (the debug-host flag), the header that
  declares kboot's entry points
- Create: `docs/t6050-atc0-host.md` in the aura tree (failure modes and the E2E record)

**Interfaces:**
- `bool aura_debug_host_attached(void)` (main.c): true when this aura run gave its proxy window to a host
  (`stage1_window_result` is `STAGE1_PROXY_CDC` or `STAGE1_PROXY_KIS`, or a stage-2 proxy session ran).
- `t6050_setup_atc()`: port 0 is exported like ports 1-5 when its `apple,t6050-combo-phy` node has
  `status = "okay"` and `apple,guest-port-reserved`, and `!aura_debug_host_attached()`; otherwise skipped as today.
  Log `FDT: T6050 ATC0 tunables copied` / `... skipped (debug host)` / `... skipped (disabled)`. `t6050_usb_for_os()`
  is unchanged.

- [ ] **Step 1: Write down the failure modes** in `docs/t6050-atc0-host.md` first (daily DTB must be untouched;
  partial export; ADT lacking port 0 entries; debug session; USB2 hand-off ordering), each with its expected outcome.
- [ ] **Step 2: Implement.**
- [ ] **Step 3: Build** like `next10-hdmi-silent-nh` (silent, no host wait; same flags and toolchain as its
  `build.log`/`toolchain.txt`) into `/Volumes/m5pro/out/aura/next10-hdmi-atc0/` with `commit.txt`, `SHA256SUMS`.
  Expected: `aura.bin` exactly 0x400000 bytes (mk-daily's m1n1 rule), no new warnings in `warnings.txt`.
- [ ] **Step 4: Commit** on `j716s-atc0-host`: `kboot_atc: T6050: export port 0's tunables when the DT enables its PHY`.
  Its hardware test is Task 8.

### Task 8: Phase 1 boots: kernel B, regression boot, then the left-rear boot

**Files:**
- Create: `/Volumes/m5pro/bench/pr-verify/kbuild-j716s-tb-ports-b/` (build of Tasks 1, 2, 4, 6) and its `-hdmidtb`
  links; `/Volumes/m5pro/bench/fast-boot/initramfs-ftab-wdt2-fsck-v8-<release B>.cpio.gz`
- Create: `/Volumes/m5pro/bench/requests/tbnet-1-left-rear.md`

- [ ] **Step 1: Build kernel B** and v8 for its release. Expected as Task 3 Step 1, plus `t6050-j716s-hdmi-atc0.dtb`.
- [ ] **Step 2: Boot 1, regression:** new aura + kernel B + daily HDMI DTB + v8. Expected: aura log `ATC0 ...
  skipped (disabled)`; `/sys/firmware/fdt` decompiled equals the daily boot's apart from `/chosen` boot-time values;
  gadget tether, dock, right port, HDMI, Wi-Fi, AirDrop as the daily. Also check `boot.bin.prev` and the stage 1 log
  for why 12-07 fell back (record the answer or "not reproduced").
- [ ] **Step 3: Boot 2, left-rear:** new aura + kernel B + `t6050-j716s-hdmi-atc0.dtb` + v8, the Ultra cable already in
  the left-rear. Expected: aura `ATC0 tunables copied`; `hpm0` (`sn201202x 1-0c` or as named) probes; USB host on
  `usb_drd0`; `thunderbolt 0-1` or the ATC0 domain shows `Apple Inc. Mac17,15`; `thunderbolt0` up; from the Ultra,
  `ping 172.31.99.7` (set by hand as in phase 0 if NetworkManager took it) and
  `iperf3` both directions recorded. Recovery: `m5-recovery-net` lines in kmsg.
- [ ] **Step 4: Gate checks on boot 2** (owner moves cables): a USB stick and a hub on the left-rear (USB 2/3 host);
  the CalDigit Element Hub moved to the left-rear trains and tunnels PCIe (`lspci` shows its devices), then back to
  the left-front; the Ultra on the right port and the left-front still link; 5 replugs on the left-rear without
  `recovery exhausted` or a stuck `contaminant`; HDMI, Wi-Fi, AirDrop unchanged; charging through the left-rear.
- [ ] **Step 5: Record** everything in `tbnet-1-left-rear.md`, update the spec's matrix and phase 1 line, and the
  memory file `j716s-thunderbolt-all-ports.md`. Push `wip/j716s-tb-ports` to `rolotrealanis98/linux` and
  `j716s-atc0-host` to the aura remote (spec: kernel branches pushed there), after `git remote -v` checks.
  If boot 2 fails in aura's export, fall back to the spec's approach B (DT-carried tunables) as a new task.
