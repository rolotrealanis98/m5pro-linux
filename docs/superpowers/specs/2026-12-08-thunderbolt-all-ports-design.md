# Thunderbolt on every J716s port, at Thunderbolt 5 speed, with a Thunderbolt Bridge

Date: 2026-12-08. Machine: MacBook Pro 16" M5 Pro (J716s, T6050), Omarchy on the daily kernel. Peer: Mac Studio M5
Ultra (J775d, macOS 27.3) over a TB5 cable.

## Intent

The owner wants all three USB-C ports of the MacBook to do what they do under macOS: Thunderbolt with Thunderbolt 5
bandwidth, and a Thunderbolt Bridge network to another Mac with the same features as macOS's. The bridge is for pushing
builds to the MacBook and for the M5 Ultra's Linux bring-up; a TB5 cable already runs from the Ultra (receptacle 1) to
the MacBook's **left-rear** port, and the owner wants that port working ("we need to have that working", "all ports
should have full support for thunderbolt and high bandwidth").

## Goals

1. **Thunderbolt on the left-rear port (ATC0)**, which today has none.
2. **Thunderbolt Bridge** in Omarchy, like macOS's: comes up by itself when a Mac is plugged into any port, a fixed
   address next to the Ultra's (172.31.99.7/24; Ultra .6, M2 Studio .5) or DHCP/link-local by choice, IPv6 link-local,
   `.local` names both ways, never takes the default route, one bridge over every Thunderbolt link.
3. **Thunderbolt 5 speed on every port**: a gen 4 link (40 Gb/s per lane, 80 Gb/s) to a TB5 partner on each of the
   three ports, measured.
4. **Feature parity per port** with macOS (matrix below), so no port is second class.

## Non-goals

- Internet sharing over the bridge (owner: not necessary).
- Thunderbolt on the M5 Ultra under Linux (separate bring-up; this work only needs the Ultra's macOS bridge).
- Daisy-chain hot-plug of PCIe bridges (pciehp) beyond what docks already need.

## Anti-goals (a failure even if the link works)

- A boot that can lose the machine with no way back. Thunderbolt bring-up kernels have hung in init before (RESULTS.md
  TB-T0); every risky boot stays attended, with a selftest image and `boot.bin.prev` intact.
- Regressing the two ports that work today (left-front dock, right port) or the daily's HDMI, Wi-Fi, AirDrop.
- A bridge that fights NetworkManager, steals the default route, or is silently blocked by the firewall.

## Where things stand (recon 2026-12-08)

- Kernel: `thunderbolt`, `thunderbolt_apple`, `thunderbolt_net` built (`=m`); software connection manager in Linux.
  Left-front (`acio@2a9ac0000`) runs a CalDigit Element Hub (TB4, 20 Gb/s x 2) with a PCIe tunnel on the daily. Right
  (`acio@381ac0000`) is enabled and waits for a partner ("router off until a USB4/Thunderbolt partner is attached");
  it trained TB3 to an Apollo x4 on test kernels. It holds an RTL8153 USB-C Ethernet adapter today.
- Left-rear (ATC0): main's `t6050-atc0.dtsi` describes PHY, usb-drd0 (OTG), hpm0 (`usb-pd@c` on spmi `28a188000`),
  acio0 + NHI + DART, apciec0 / `pcie-tunnel-0`, all disabled; `t6050-atc0-enable.dtsi` exists and the J716s does not
  include it. The daily's tether block (`t6050-j716s.dts:1187-1226`) turns usb-drd0 into a plain `snps,dwc3`
  peripheral (the USB recovery gadget, dropbear in the initramfs) and leaves hpm0 off, so Linux does not see the port
  at all. The Ultra sees "a Macintosh" there (hpm0's firmware answering on its own, USB2 routed by the loader).
- Loader (aura `16ab9c11`, `kboot_atc.c:1184-1205`): `t6050_setup_atc()` skips port 0 ("carries aura's debug link"),
  so port 0 gets neither its PHY tunables nor its CIO4 PLL tables; `t6050_usb_for_os()` (`main.c:94`) hands port 0 to
  the OS as a USB2 gadget (needed: without it the CPU wedged before the watchdog was fed).
- Prior attempt: branch `j716s-atc0-host` (11-16, never booted, `contrib/pending/atc0-host/`). Its DT is now largely
  redundant with main's; its tipd patch (renegotiate the inherited boot-port USB2 connection for `apple,j716s`) is not
  in daily4 and has to be re-ported. It does not apply to daily4.
- Speed: `apple.c` passes a Gen4 cable word to the router firmware when the PD EUDO says cable speed 4 and the host
  router advertises Gen4 (`apple.c:2775-2811, 4440-4482`). No gen 4 link has ever been observed on Linux. T6050 sets
  `no_asym` (120/40 asymmetric dropped the link) and `no_host_clx` (`apple.c:325-350`). `QUIRK_NO_RETIMER_SCAN` is set.
- Retimers: `uatcrt0@18`, `uatcrt1@19`, `uatcrt2@1a` (compatible `atcrt`) on i2c6 = `/soc/i2c@505028000`; no DT
  nodes, no Linux driver. macOS drives them from the AP (`com.apple.driver.AppleTypeCRetimer`, class
  `AppleTypeCRetimer`, I2C, user client `AppleTypeCRetimerUserClient`); the Ultra has six (`uatcrt0..5`, i2c7).
  Whether gen 4 needs them programmed is unknown (`docs/macos-scan-checklist.md` TB-2). Router firmware also talks to
  something called `at_rt` (register 8/12 timeouts after sleep).
- Host-to-host (XDomain / thunderbolt_net to macOS): never tested on this driver.
- Omarchy networking on the MacBook: NetworkManager + avahi + ufw (active, logs blocks); systemd-networkd inactive.
- The Ultra's Thunderbolt Bridge: `bridge0`, manual 172.31.99.6/24, members added per Thunderbolt port.
- Found on the way: the MacBook booted `boot.bin.prev` (12-02 daily, `22f9b569`) at 12-07 16:05 after a reboot from
  the promoted `3182802a` at 09:51 with nothing logged between. Cause unknown (failed primary boot, or macOS in
  between). The first attended boot of this work re-checks it.

## Feature parity matrix (target: every cell yes on all three ports)

| Feature (macOS has it) | Left-rear ATC0 | Left-front ATC1 | Right ATC2 |
|---|---|---|---|
| USB 2/3 host, charging (PD sink) | host yes (CalDigit hubs, the Ultra's USB2); charging not tried (the Ultra sources it) | yes | yes |
| USB4/TB link + PCIe tunnel (docks, NVMe) | **yes** (CalDigit, 12-08) | yes (TB4 hub) | yes (TB3, test kernels) |
| Gen 4 / 80 Gb/s link | **yes** (Ultra, 12-08) | not seen (no TB5 partner on it yet; same PHY/ACIO tunables as the others) | **yes** (Ultra, 12-08) |
| Thunderbolt networking (XDomain) + bridge | **yes** (bridge 28 / 24 Gb/s, 12-08) | untested | **yes** (Ultra, 12-08) |
| DisplayPort over USB4 / DP alt mode | untested | untested | untested |
| Survives unplug, replug, sleep/wake | replug yes (5x), sleep untested | unplug yes; sleep partly | replug yes (2x), sleep untested |

## Approaches considered

**Left-rear Thunderbolt**

- **A. Variant DT from main's `t6050-atc0-enable.dtsi` + loader fills port 0 on request (chosen).** A J716s DT
  option (`T6050_J716S_ATC0_HOST`) includes main's enable file and drops the tether block; aura's
  `t6050_setup_atc()` copies port 0's tunables and PLL tables like ports 1/2 when the DT opts in (a `chosen`
  property), and keeps its USB2 hand-off; the tipd renegotiation patch is re-ported. Smallest kernel diff, the tables
  come from the same code that already works for ports 1/2, upstreamable.
- B. Variant DT carrying the tunables itself (the 11-16 approach). No loader change, but the CIO4 PLL tables are per
  machine and only the loader reads them; hand-copied tables are the main risk. Kept as the fallback if a loader change
  turns out to be unsafe.
- C. Keep the gadget and add Thunderbolt on the same port (dual role). Blocked: the T6050 combo PHY implements host
  mode only (`dwc3_apple_host_only()`), so this needs PHY device-mode work first. Not now; the Thunderbolt link to the
  Ultra replaces the gadget as the recovery link instead (owner agreed).

**Thunderbolt Bridge on Omarchy**

- **NetworkManager bridge (chosen).** Bridge connection "Thunderbolt Bridge" with port profiles matching
  `thunderbolt*`, like macOS's `bridge0`; manual 172.31.99.7/24 by default, never-default, IPv6 link-local; avahi
  for names; a ufw rule for the bridge; `omarchy-thunderbolt-bridge` CLI and an Omarchy menu entry.
- A plain wired profile on `thunderbolt0` only: simpler, but each port/peer is a new interface; not macOS-like.
- systemd-networkd: would fight NetworkManager. Rejected.

**Thunderbolt 5 speed**

- **Measure first, then retimers (chosen).** Prove the gen 4 path with TB5 partners (Ultra; CalDigit TS5 Plus) and
  the Gen4 cable word; if links stay at gen 3 or fail at gen 4, describe the retimers in the DT and write an `atcrt`
  I2C driver from the macOS kext's behaviour (static analysis of `AppleTypeCRetimer` in the 27.3 kernelcache, plus I2C
  traces where the hypervisor can take them).
- Retimer driver first: blind without evidence that the retimers are the limit.

## Recovery link after the change (owner agreed)

The left-rear stops being the USB recovery gadget. The initramfs gets `thunderbolt`, `thunderbolt_apple`,
`thunderbolt_net`, brings up `thunderbolt0` with 172.31.99.7/24 when a Mac is on any port, and its dropbear (already
on all interfaces) answers there; `usb-gadget-net` failing ("no UDC") no longer stops the rest. Wi-Fi and Tailscale
stay as backups; selftest / `boot.bin.prev` / stage 1 A/B stay as they are. Until this is proven, test boots keep the
gadget path in their initramfs too.

## Owner's answers (2026-12-08)

- TB5 test hardware: the M5 Ultra, and the CalDigit TS5 Plus only when the Ultra can spare it (it is the Ultra's
  dock). So the Ultra is the TB5 partner for every port, by moving its one TB5 cable; the Thunderbolt Bridge link is
  tested first.
- macOS is still installed on the MacBook; an attended macOS boot for the baseline is fine.
- The owner is at the desk for attended boots and cable moves.

## Phases and gates

0. **Bridge link spike, no kernel change. Done 2026-12-08** (`/Volumes/m5pro/bench/requests/tbnet-0-spike.md`).
   Right port to the Ultra: **Gen 4, 40 Gb/s x 2 symmetric**, XDomain login to macOS works, ping 0.2 ms, iperf3 at
   MTU 1500 MacBook->Ultra 22-25 Gb/s, Ultra->MacBook 9 Gb/s (1 stream) / 19 Gb/s (4). Gen 4 needed no retimer
   driver on this port. Two PD-controller driver bugs found, both now phase 1 work on every port:
   - an SPMI parity error at attach wedges the SN201202x (selects no longer confirmed; the recovery loop never sends
     an SPMI WAKEUP; a driver rebind revives it): the recovery must wake the controller and redo the attach's S0;
   - liquid detection left in state 3 by that wedge keeps the port disabled until a replug: the driver must restart
     a stuck measurement after a recovery instead of waiting for a plug.
   Also for phase 2: NetworkManager grabs `thunderbolt0` as a DHCP "Wired connection" by itself, `.local` answers
   come back on LAN addresses, and the Linux receive side is the slower direction.
1. **Left-rear Thunderbolt.** Branch from the daily kernel (`wip/j716s-awdl-daily4`); DT option + tipd re-port; aura
   change on its own branch; one attended selftest boot (loader, DTB, kernel, initramfs with TB recovery).
   Gate: on the left-rear port, the Ultra trains a USB4 link and shows as an XDomain peer; a TB4/TB5 dock trains and
   tunnels PCIe; left-front and right still work; HDMI, Wi-Fi, AirDrop unchanged.
2. **Thunderbolt Bridge.** Make XDomain to macOS work (driver fixes as needed); package the NetworkManager bridge
   under `contrib/omarchy-mac/thunderbolt-bridge/` with install script, CLI, menu entry, ufw rule, tests.
   Gate on each port: `ssh rolo@m5.local` and back to `m5pro.local`, `iperf3` both directions recorded, unplug/replug,
   sleep/wake, default route unchanged.
3. **Thunderbolt 5.** Gen 4 on each port to the Ultra (TS5 Plus when free); retimer DT + driver if needed.
   Gate: sysfs `generation` 4 with 40 Gb/s lanes on all three ports; throughput measured (tbnet and NVMe through a
   tunnel). Asymmetric 120 Gb/s is attempted after symmetric 80 works; it stays off if it still drops.
4. **Parity sweep.** DisplayPort over USB4 / DP alt mode per port, sleep/wake per port, charging per port, the
   matrix above re-filled with evidence. Becomes the daily once every gate holds.

Each phase ends with its record in `/Volumes/m5pro/bench/requests/` and the README/matrix updated; kernel changes go
on branches pushed to `rolotrealanis98/linux`, userspace in this repo.

## Calls made while writing this (owner can override)

- **Parity means macOS's numbers.** Phase 3 starts with a macOS baseline: what link generation and speed macOS gets
  on each MacBook port to the Ultra and to the TS5 Plus (`system_profiler SPThunderboltDataType`, `ioreg` retimer
  state). A port's Linux target is what macOS reaches on it; if macOS does not reach gen 4 on a port, neither must
  Linux.
- **Loader risk is bounded by the boot file.** aura lives in the boot file's loader slot, not in stage 1, so a bad
  aura is rolled back like any test boot (selftest restore of `boot.bin.prev`, stage 1 A/B). The port-0 fill only
  runs when the DT opts in, so the daily's DTB behaves exactly as today with the new aura. Approach B stays the
  fallback if the fill misbehaves.
- **Recovery without the gadget.** The initramfs also brings up USB Ethernet (`r8152`, the right port's RTL8153 and
  the docks' adapters) as a recovery link next to `thunderbolt0`; with selftest's 90 s auto-revert that covers an
  initramfs that never gets Wi-Fi.
- **Promotion per phase.** A phase's result becomes the daily when its gate holds and nothing regresses; a gap in a
  later phase does not hold back an earlier phase. A cell of the matrix that cannot be reached is recorded with its
  evidence, not hidden.
- **Asymmetric 120 Gb/s.** One bounded root-cause attempt after symmetric gen 4 works on all ports; if it still
  drops the link, `no_asym` stays and the matrix says why.
- **Bridge loops.** STP off (macOS's `bridge0` runs with forward delay 0; Linux's STP default would hold every link
  30 s before forwarding). A loop needs two Macs cabled to each other and to the MacBook; documented, not guarded.
- **The Ultra.** Driven over `ssh m5` for pings, `iperf3` and read-only state only; no sleep, reboot or settings
  change on it beyond the bridge it already has. Cable moves and attended MacBook boots are asked for.

## Left to the builder

- DT property and option names, file split, and whether the ATC0 variant becomes the default DTB once phase 1 passes.
- The aura opt-in mechanism (a `chosen` property name, or a DT-node marker).
- The test order inside each phase, scripts, and run folders (`/Volumes/m5pro/bench/tbnet-20261208/` exists).
- How the CLI and menu entry look, following the AirDrop/AirPlay plugins' conventions.
- When a driver fix goes upstream (aurora PR) versus staying on the J716s branch.
