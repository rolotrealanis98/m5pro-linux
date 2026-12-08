# thunderbolt-bridge

macOS's Thunderbolt Bridge on Omarchy: plug a Mac into any Thunderbolt port and the MacBook is on a private network
with it, for pushing builds, ssh and file copies between the two. Like macOS's `bridge0`, every Thunderbolt network link
(one per Mac, any port) joins one bridge, `tbbridge0`, with one address.

- **Address:** 172.31.99.7/24 by default, next to the Macs' Thunderbolt Bridges (M5 Ultra .6, M2 Studio .5).
  `omarchy-thunderbolt-bridge address dhcp|link-local|A.B.C.D/NN` changes it. IPv6 link-local is always on.
- **Never the default route** (`ipv4.never-default`), no DNS from it: internet traffic keeps going out Wi-Fi/Ethernet.
  No internet sharing.
- **Names:** avahi already answers on every interface, so the Macs find `m5pro.local` on the bridge and the MacBook
  finds `<Mac>.local`. A Mac's name also resolves to its LAN addresses; `omarchy-thunderbolt-bridge status` lists the
  Macs seen on the bridge with their bridge addresses.
- **Firewall:** a ufw rule lets everything in on `tbbridge0` (`omarchy thunderbolt bridge`): the other end is a
  machine you cabled to this one.
- **No spanning tree, no forwarding delay** (macOS's bridge has neither): a link carries traffic as soon as it is up.
  Two Macs cabled to each other and to the MacBook would make a loop; not guarded.
- NetworkManager no longer makes a DHCP "Wired connection N" for a Thunderbolt link (`60-thunderbolt-bridge.conf`).

Menu: Setup → Thunderbolt Bridge (turn on/off, status).

```
$ omarchy-thunderbolt-bridge
Thunderbolt Bridge: on (tbbridge0)
  address: 172.31.99.7/24
  configured: manual 172.31.99.7/24
Thunderbolt network links:
  thunderbolt0  left-rear  Mac17,15  40 Gb/s x 2  (in the bridge)
Macs on the bridge:
  Rolandos-Mac-Studio-M2.local 172.31.99.5
  Rolandos-Mac-Studio-M5.local 172.31.99.6
```

| | |
|---|---|
| Scope | generic (NetworkManager 1.58, ufw, avahi); port names in `status` are the J716s's (T6050) |
| Needs | `thunderbolt_net` with "Log in again after the remote host logs out" (kernel `wip/j716s-tb-ports` bb263b3cf753): without it, taking a port down and up (the bridge's own on/off) leaves a link to macOS dead until a replug |
| Installed | `/etc/NetworkManager/system-connections/thunderbolt-bridge{,-port}.nmconnection` (0600), `/etc/NetworkManager/conf.d/60-thunderbolt-bridge.conf`, `/usr/local/bin/omarchy-thunderbolt-bridge`, a ufw rule, two menu rows |
| Install | copy this folder to the MacBook, `sudo bash install.sh [USER]` |
| Undo | `sudo bash install.sh --uninstall [USER]` |
| Tests | `bash tests/test-cli.sh` (fake /sys, stub nmcli/ip/ufw/avahi-browse; macOS or Linux) |
| Upstream | Omarchy could carry it as a network option; not submitted |

**Measured (2026-12-08, J716s left-rear to the M5 Ultra, macOS 27.3, Gen 4 40 Gb/s x 2, MTU 1500, iperf3 -P 4):**
MacBook → Ultra 27.6-28.4 Gb/s, Ultra → MacBook 23.2-23.7 Gb/s through the bridge (30.3 / 23.7 on the bare
`thunderbolt0`); ping 0.2 ms; spreading receive work over the CPUs (RPS) changed nothing, so it is not set. 5 driver
unbind/bind, 3 link down/up and 2 bridge off/on cycles relinked (8 s, 3 s, 2 s). Not yet tested here: a real unplug
and replug with the bridge, sleep/wake, two Macs at once, the other two ports.
