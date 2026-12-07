# omarchy-airdrop

AirDrop for Omarchy on the J716s: receive from and send to iPhones and Macs over the N1's own AWDL (`awdl0`). Also an
AirPlay receiver (UxPlay): iPhones and Macs mirror their screen or play audio to this Mac, peer-to-peer over AWDL
like to an Apple TV (no shared Wi-Fi network needed), and on the LAN.
Receiving: from everyone, or only from your contacts (imported from a vCard file); sending: to devices set to Everyone. It replaces the airdrop-13 test scripts (responder, neighbour helper, BLE advert, OpenDrop wrapper,
sender). Work log and evidence: `/Volumes/m5pro/bench/requests/airdrop-14-userspace.md`,
`/Volumes/m5pro/bench/requests/airdrop-16-polish.md`; interface for UI work:
`/Volumes/m5pro/bench/airdrop/integration/DAEMON-API.md`.

| | |
|---|---|
| Scope | t6050 (needs the AWDL kernel: the `centauri_awdl` genetlink family, or the ACI debugfs probe) |
| Status | installed on the MacBook 2026-12-06; Studio <-> MacBook verified both ways (see "Verified") |
| Installed | `/usr/local/bin/omarchy-airdrop`, `/usr/local/lib/omarchy-airdrop/` (package, daemon, agent, `aci-probe.py`, `certs/` = Apple's public root and AAI2 CA certificates, pinned), `/etc/omarchy-airdrop.conf`, `unit:omarchy-airdropd.service`, `unit:omarchy-airdrop-sleep.service`, `unit:omarchy-airdrop-agent.service` (user), `/etc/NetworkManager/conf.d/90-awdl0-unmanaged.conf`, `/usr/share/folio/plugins/airdrop/`, ufw rules (8770-8771/tcp, 5353/udp, in on awdl0; AirPlay 7000,7001,7100 tcp/udp on awdl0 and from private LANs, 5353/udp from private LANs), Trigger > AirDrop rows; UxPlay (AUR package, `install-uxplay.sh`) in `~/.config/omarchy/extensions/omarchy-menu.jsonc` |
| Install | `sudo contrib/omarchy-mac/airdrop/omarchy-airdrop/install.sh --user NAME` (runs `install-item.sh airdrop/omarchy-airdrop`, then the steps below) |
| Undo | `sudo contrib/omarchy-mac/airdrop/omarchy-airdrop/install.sh --user NAME --remove` (received files stay; `/var/lib/omarchy-airdrop` keeps the instance id and the certificate) |
| Upstream | t4t5/owly (MIT, Rust) is the long-term home (airdrop-9 plan M4-M6); this service is the reference behaviour to port |

## Use

- Menu: Trigger > AirDrop > Receive 10 min / Receive from contacts 10 min / Stop receiving / Send file… (file chooser,
  then the device list).
- Files (Folio): right-click > Share > AirDrop.
- CLI: `omarchy-airdrop status | receive on [--minutes N] [--contacts] | receive off | devices | send FILE... [--to NAME] |
  accept [ID] | decline [ID] | cancel [ID] | watch | pick-send | contacts import FILE.vcf | contacts list | contacts clear
  | contacts status | airplay on|off|toggle|status` (`--json` on status/devices/send/airplay, `devices --stream`).
- Incoming: a notification "AirDrop: <sender> wants to send <file>": click = Accept, right-click = Decline (also in
  `makoctl menu`); no answer in 60 s declines. Accepted files go to `~/Downloads` (" (1)" on name clashes), then
  "Received X from Y" (click opens the folder in Files). If the sender cancels or its connection drops before you
  answer, the notification goes away (within a second when its reset arrives, within about 10 s when AWDL loses it),
  a late Accept is refused and nothing is saved.
- The receive window lasts 10 minutes (`--minutes N`, 1-60). When it ends, or on `receive off`, a file you accepted
  that is still arriving may finish (at most 60 s more, AWDL stays up for it); suspend, lid close and Wi-Fi off cut it
  at once (nothing is saved).
- **Receive from contacts only** (`receive on --contacts`, menu "Receive from contacts 10 min"): export your contacts
  as a vCard file (Contacts on the Mac or iCloud.com: select all, Export vCard), then
  `omarchy-airdrop contacts import contacts.vcf` (stored in `~/.config/omarchy-airdrop/contacts`, mode 0600, only names,
  email addresses and phone numbers). A sender is answered only when its Apple-signed validation record verifies
  against Apple's CA and one of its hashed identifiers is one of your contacts' (see `contacts.py` for the
  normalizations tried; Apple's is not public). Others do not see this Mac, and an `/Ask` from them is refused without
  a prompt. Phone numbers written without a country code get `contacts_country` (default 1) from
  `/etc/omarchy-airdrop.conf`. Receive side only: this Mac never shows up as *your* contact on other devices (that
  needs an Apple ID identity it does not have), so a sender in Contacts Only mode cannot see it.
- The other side: an iPhone/Mac needs AirDrop set to Everyone. A Mac receiving from us keeps us in its list only while
  its display is on (macOS drops BLE senders with the screen off).

## AirPlay receiver

- `omarchy-airdrop airplay on [--minutes N] | off | toggle | status [--json]`; menu Trigger > AirDrop > AirPlay
  receiver / Stop AirPlay receiver; the bar panel and a key (`../omarchy-airdrop-ui`). On the iPhone or Mac: Control
  Center > Screen Mirroring (or the AirPlay audio menu) > "m5pro Linux". The first time a device connects it asks for a
  code: a notification shows it ("AirPlay code"); the device is then remembered (UxPlay's register file; the Mac
  remembers the code too and connects without asking from then on). While a sender mirrors, a notification "<sender>
  is mirroring to this Mac" stays up with a Stop button (turns the receiver off; the note goes when the stream ends).
  It turns itself off after 30 minutes without a sender (`--minutes`, `airplay_idle_minutes`), and on suspend, lid
  close and Wi-Fi off, like AirDrop's receive window.
- **Security choice: the code stays on (`airplay_pin=random`, the default).** Peer-to-peer AirPlay has no network to
  trust: any Apple device in Wi-Fi range can find the receiver while it is on. A Mac cannot even use AWDL without it:
  macOS 27.3 offers AWDL only to receivers that do legacy pairing (feature bit 27) and then always pairs with a code
  (with `airplay_pin=off` it says "No Infrastructure or AWDL or NAN transports are available", airplay-22). So: a code
  for each new sender (shown on this Mac), paired senders remembered, the receiver on only while wanted (idle off,
  `--minutes`), a visible "is mirroring" note with Stop. `airplay_pin=off` is for the LAN only.
- Needs UxPlay master: `sudo ./install-uxplay.sh --user NAME` builds the AUR package `uxplay-git` (FDH2/UxPlay 1.74,
  GPLv3; not vendored) with `patches/uxplay-pin-mode.diff` and avahi's dns_sd, and installs it, plus gst-plugins-bad
  (`v4l2slh264dec`/`v4l2slh265dec`: the AVD hardware decoder, picked by decodebin at rank primary+1) and
  gst-plugin-va. The 1.73.7 release (`--release`) rejects macOS 27's 20-byte SRP proof; unpatched master crashes in
  SETUP right after a successful PIN pairing (FDH2/UxPlay issue 646). The patch also closes a PIN bypass (a plain
  `/pair-setup` skipped the register check) and keeps the TXT records for `/info` when avahi is off. Video goes to a
  native Wayland window (`waylandsink`, Hyprland class `uxplay`), sound to PipeWire.
- How an Apple sender finds a peer-to-peer receiver (measured on the Studio, macOS 27.3, airplay-20): with the AirPlay
  picker open, its AirPlay browser (AirPlayXPCHelper) runs in "Detailed" mode: it advertises BLE "AirPlay Source"
  (Apple type 0x0A, flags 0x13 = ActivateNAN + ActivateAWDLNormal + HasAuthTag, plus an auth tag) and browses
  `_airplay._tcp` and `_raop._tcp` on all interfaces including AWDL, `_airplay-p2p._tcp` on awdl0, and `_airplay._tcp`
  over Wi-Fi Aware (NAN). An Apple TV keeps AWDL up and simply has its normal `_airplay._tcp`/`_raop._tcp` records on
  awdl0 ("FullAWDL"); a Mac receiver advertises a short `_airplay-p2p._tcp` record only while a BLE AirPlay Source is
  near ("PartialAWDL"). We do what the Apple TV does: no BLE needed (a receiver's BLE "AirPlay Target", type 0x09 with
  its IPv4 address and port, only helps on a shared network; across networks the sender ignores it: "NAT present").
  To *connect*, the sender's Wi-Fi driver must accept the peer as an AirPlay sink: its AWDL data path state flags need
  0x0040 (AirPlay sink) and 0x0400 (solo mode), else "airplayToATVAllowed ... is not an Apple TV" and the connect
  fails at once; during the session the sender runs AWDL in `RealTimeGroup` (all slots on one channel) and the sink
  must follow it. Both are done by the kernel (centauri_awdl API v2, `wip/j716s-awdl-daily4`, KERNEL-API.md section 9):
  `airplay on` sends `SET_ROLE AIRPLAY=1` (data path state 0x8f43; off: 0x8b03 again) and the kernel then runs the
  sender's channel sequence within what keeps the N1 and wlan0 up. On an older kernel the command is refused
  (EOPNOTSUPP): logged, AirPlay still runs (LAN; over AWDL a Mac then refuses to connect). The probe backend sends the
  flags with `aci-probe.py template --dps-flags`.
- Design: the daemon runs UxPlay as the desktop user in their session (environment from the user manager), reads its
  exact TXT records from `GET /info?txtAirPlay&txtRAOP` (no CSeq: UxPlay's BLE-discovery form) and answers
  `NAME._airplay._tcp` and `DEVICEID@NAME._raop._tcp` on awdl0 with the EUI-64 address (`mdns.Responder` with several
  services), holding AWDL up while the mode is on. UxPlay listens on `::` too, so the sender's link-local connection
  over awdl0 lands on it; its own avahi records cover the LAN (`airplay_lan=no`: UxPlay gets no system bus, `-ble`
  lets it run without them, only awdl0 is announced). Fixed ports `7100,7000,7001` (TCP and UDP), a stable device id
  from our instance id, `-pin` (a random code per new sender, `-reg` remembers paired senders: UxPlay's README says
  macOS needs legacy PIN pairing over AWDL), `-h265` (less data over AWDL), `-nohold`, `-key` in
  `~/.config/omarchy-airdrop/`. A UxPlay that exits on its own is started again (more than 3 times a minute: off).
- Settings (`/etc/omarchy-airdrop.conf`): `airplay_name`, `airplay_awdl`, `airplay_lan`, `airplay_pin`
  (`random` | `off` | 4 digits), `airplay_idle_minutes`, `airplay_ports`, `airplay_h265`, `airplay_videosink`,
  `airplay_args` (more UxPlay options), `uxplay` (path).
- Firewall (install.sh): 7000,7001,7100 TCP and UDP in on awdl0 and from private LAN ranges, 5353/udp from private LAN
  ranges (avahi).

## Design

Own small Python 3 service, standard library only (no OpenDrop, no packages). OpenDrop is GPLv3, unmaintained and
breaks on Python 3.13+ / setuptools >= 81 (the MacBook has 3.14), and needed four monkeypatches for macOS 27; Everyone-mode
receive/send is small (TLS + plists + cpio/dvzip + mDNS + one BLE advert). Owly stays the long-term home.

- `omarchy-airdropd` (system service, root: netlink/debugfs, `SO_BINDTODEVICE`, `AF_PACKET`, BLE mgmt socket). Files
  are never touched as root: uploads are extracted, and files to send are read, by child processes running as the owner
  (`archive.py extract|scan|pack`). Control socket `/run/omarchy-airdrop/control.sock` (root and the owner only,
  `SO_PEERCRED`), state `/run/omarchy-airdrop/state.json`.
- AWDL (`awdl.py`), chosen at each start: `kernel` = genetlink `centauri_awdl` (KERNEL-API.md v1; the kernel keeps
  the sync parent and the peers' static neighbours), else `probe` = the airdrop-13 sequence (`aci-probe.py configure`,
  `start --full --seq default --metric 65 --psf minht --mif minht --dps mac`, `template` again after the election joined)
  plus the sync pin (debugfs `sync MAC` to the tree's master) and static `fe80::<eui64> nud permanent` neighbours here.
  Then EUI-64 link-local only (`addr_gen_mode=0`, `accept_dad=0`). AWDL runs only during the receive window, a scan or
  a send; it stops on suspend (`omarchy-airdrop-sleep.service`, before `sleep.target`), lid close (logind `LidClosed`),
  wlan0 down, or when AWDL vanishes (firmware restart).
- mDNS (`mdns.py`): our `_airdrop._tcp` instance on awdl0 only (announce, answer, goodbye); browsing with one-shot
  queries from an ephemeral port, answers read with `AF_PACKET` below ufw.
- BLE (`ble.py`): the Everyone trigger while scanning/sending: Apple type 0x05, version 01, zero hashes, 100 ms,
  no timeout.
- Receiver (`receiver.py`): HTTPS on awdl0:8771, a thread per connection (sharingd keeps idle pre-warmed connections),
  chunked bodies, `/Upload` matched to its `/Ask` by TransferID (macOS may send it before the user answered),
  `application/x-dvzip` (compressed and stored records) and gzip cpio. An upload ends when its archive is complete
  (the cpio trailer and the rest of the dvzip record holding it are in; every entry before it was written at the size
  its header gives), not when the body does: macOS 27 sends the chunked body's terminator with the last data or not
  at all, and then waits for our answer (airdrop-18). Everything read goes to the extractor at once (unbuffered pipe),
  reading happens in the connection's own thread and stops as soon as the extractor reports; 30 s without data fails
  the upload (nothing saved unless the archive was already complete). The `/Upload` body's framing (chunk sizes, how
  it ended, what came after our answer) is logged at debug. A waiting
  `/Ask` connection has TCP keepalive (2 s idle, 2 s interval, 4 probes): macOS's Cancel is a single RST over AWDL,
  which can be lost. Every connection is tracked with the socket that owns its descriptor; `stop()` shuts idle,
  pre-warmed and handshaking ones at once, and `drain()` lets accepted uploads finish (bounded) and then cuts the rest
  with a RST.
- Contacts (`contacts.py`): vCard import, record verification with `openssl cms -verify` against the pinned AAI2
  certificate (SHA-256 pins checked before use; signer CN must be `AppleIDValidationRecordSigning*`), record age
  check, SHA-256 of normalized emails/phones. No BLE short-hash pre-filter (optional; this receiver keeps AWDL up for
  the whole window anyway).
- Sender (`sender.py`): one request per TLS connection, `/Ask` with TransferID/TransferType/Items/Files then `/Upload`
  at once on a second connection (TransferID + TotalBytes, chunked, dvzip with one record per cpio entry and at most
  64 KB per record, a `.` entry first, as macOS does); connects retried. Records are compressed four at a time (zlib
  lets go of the GIL), in order, and a record whose middle does not shrink at level 1 (photos, videos, archives) is
  wrapped at level 0 instead of compressed (airdrop-19: the sender had been the limit, 15 MB/s on the wire for text).

## Verified (2026-12-06, Mac Studio macOS 27.3)

Probe backend (kernel 7.3.0-g7826295d7ff0):

- Studio -> MacBook: 400 KB text files from the Studio's share picker, prompt shown by mako, accepted through the
  notification's default action (`makoctl invoke`, what a click does) and through `omarchy-airdrop accept`;
  sha256 identical; decline by dismissing the notification (nothing saved). After the stall fix: 3/3 in a row.
- MacBook -> Studio: 59 B, 1 MB, 2 MB, 5 MB and 25 MB files (25 MB in ~47 s after Accept) and a folder with a
  subfolder; sha256 identical on the Studio. Cancel of a waiting send (`omarchy-airdrop cancel`).
- Sleep hook (`systemctl start omarchy-airdrop-sleep.service`): receive off, awdl0 removed, BLE off.
- Install, reinstall (config kept, no stale backups) and `--remove` (units, files, ufw rules, menu rows gone; the
  NetworkManager file falls back to the airdrop-13 copy it replaced).
- Throughput: `python3 tests/bench_loopback.py` (loopback only; `--quick`, `--kinds`, `--stages`) drives the real receive
  path (TLS, chunked dvzip, the extractor child) and send path stage by stage and end to end, with the CPU use of each
  process: on a Mac Studio the receive path takes 110 to 880 MB/s of wire bytes (small files the least, random data
  the most) and the send path 60 (text) to 670, both far above the radio.
- Unit tests: real macOS 27 captures in `tests/fixtures/`; the incoming-ask tests run the daemon and receiver over
  loopback TLS and need `openssl`; the record tests sign test records with a throwaway CA made by `openssl`.
- Kernel backend (kernel 7.3.0-gf000e3418310 with the `centauri_awdl` API, random AWDL MAC per start, in-kernel
  sync and neighbours; AWDL up in under 0.1 s): Studio -> MacBook 2/2 PASS through the notification, MacBook ->
  Studio 3 MB PASS; sha256 identical.
- Sender cancels or drops before the prompt is answered (2026-12-06): the receiver watches the /Ask connection, so the ask
  is dropped within 0.5 s (`ask_closed` result `cancelled`), the notification is dismissed (checked against mako on the
  MacBook with a fake daemon feeding the installed agent), a late Accept is refused and nothing is saved (loopback TLS
  tests, also on the MacBook). Over the air: see airdrop-16 below.
- airdrop-16 (2026-12-06, kernel backend, 7.3.0-gf000e3418310): Cancel on the Studio while the prompt is pending ->
  ask gone 1.0 s later (RST arrived), transfer `cancelled`, notification dismissed, late `accept` refused, nothing saved
  (c3, c8); with the Studio's RST dropped on purpose (the loss seen in c2) -> gone 8.6 s later by keepalive (c7).
  Accept after 20 s with keepalive on: r30, r31 PASS; r20 (mako), r35 (cli) PASS. Window ended (`receive off`) at 6.5 of
  30 MB: upload finished 23 s later, sha256 identical, AWDL down after it, no connection left (w3). Sleep hook at
  6.6 of 30 MB: cut at once, nothing saved, no staging folder, no connection left (w6). 30 MB random file =
  stored dvzip records (failed before this fix: w1). Contacts only: the Studio's record verifies against the pinned
  AAI2 (signer AppleIDValidationRecordSigning05, 4 hashes); with a placeholder-only contact list the Studio's
  `/Discover` got no name and the picker did not list this Mac for 60 s (k1); an `/Ask` from the Studio's cached entry
  was refused with no prompt (k5).
- airdrop-18 (2026-12-06, kernel 7.3.0-g978226baa696): the ~30 s late answer to a third of Studio uploads. macOS
  sends the chunked body's terminator in the TLS record of its last data, or not at all (7 of 16), and then sends
  nothing until our answer (then close_notify and FIN). The receiver already stopped at the cpio trailer, but the end
  of the archive sat in the extractor pipe's buffer (128 KiB on Python 3.14) until the 30 s no-data timeout. Fixed as
  above. 10/10 Studio -> MacBook in a row (1 KB, 400 KB and 5 MB text, a 2.3 MB noise JPEG, a folder; twice each,
  mako and CLI accept): sha256 identical, `/Upload` answered at most 0.01 s after the last data on the MacBook and
  0.24 s after the Studio sent it (its awdl0 capture), 4 of them without a terminator.
- Unit tests: `python3 -m unittest discover -s tests` (107 tests; 2 Linux-only).
- End-to-end procedure: `tests/e2e-studio.sh recv N [mako|cli] [WAIT] [text|1k|5m|photo|folder]`, `recv-cancel N`,
  `recv-stop N off|suspend`, `send N [BYTES]`, run on the Studio.

## Open issues

- **Peer-to-peer AirPlay from a Mac works (airplay-22, 2026-12-07)**: Mac Studio (macOS 27.3, Wi-Fi off) -> MacBook
  over awdl0 only, kernel `wip/j716s-awdl-daily4`, patched UxPlay master: first pairing with the code, later ones from
  the register; 4K mirroring at 27-30 fps, Studio screen -> decoded frame on the MacBook 154-215 ms (median ~205 ms),
  AirPlay audio plays, wlan0 0 % loss, AirDrop 24-37 MB/s alongside. Open: if this Mac loses its register
  (`~/.config/omarchy-airdrop/airplay.register`), a Mac that paired before sends its remembered code, pairing fails
  ("The password is incorrect") and typing the new code into that password dialog did not help in the test; remove
  the receiver's saved AirPlay password on the Mac (Keychain Access) or set `airplay_pin` to the old code once.
  The owner's iPhone is not tested yet. Records: `requests/airdrop-21-airplay-kernel.md`, `airdrop-22-airplay-e2e.md`.

- AWDL datapath on the probe kernel: Studio -> MacBook uploads sometimes lost the end of the TCP stream (no more data,
  no FIN on an established awdl0 connection), and once the Studio's upload connect timed out (`NWError 60`). The
  receiver finishes when the archive is complete and gives up after 30 s without data. Not seen on the kernel backend
  (few runs); part of what looked like this was macOS's missing terminator (airdrop-18).
- macOS gives up on its own `/Ask` after about 45 s ("ASK request timeout"), before our 60 s prompt timeout: the prompt
  then closes as `cancelled`.
- macOS keeps an unanswered prompt after our send failed or was cancelled, and accepting it later still saves the file
  (it already holds the whole upload). Stale prompts also make `tests/e2e-studio.sh send` refuse to press (by design).
- iPhone: not tested yet (needs the owner with an iPhone set to Everyone).
- Contacts only, positive case not run yet: needs a vCard with an email address or phone number of an Apple ID that
  sends (for the Studio: the owner's own). Test: `omarchy-airdrop contacts import me.vcf`, `receive on --contacts`,
  send from the Studio: the MacBook must be listed, the prompt reads "<sender> (<contact name>) wants to send ...". If
  it is not listed, the normalization guess is wrong (journal: "not answered (contacts only: not in contacts)" means
  the record verified but no hash matched).
- The filter is not proof against replay: the sender's TLS certificate is not tied to the record, so someone who
  captured a contact's record (every receiver gets it) could pass. A sender's picker may also show this Mac from a
  cache of an earlier Everyone window; its `/Ask` is refused then.
- Being a contact for others (Contacts Only sending, showing up as the owner's contact) needs Apple ID identity
  material from Apple; not done and not planned here.
- AWDL unicast from the Studio is sometimes lost for minutes while multicast (mDNS) still arrives: the Studio's SYNs
  never reach awdl0 (`/Volumes/m5pro/bench/airdrop/integration/e2e-20261206/airdrop16-*`), often right after a
  cancelled send; the Studio then fails with NWError 60 or stays "Waiting…". Restarting receive sometimes helps. For
  the kernel agent (see `integration/NOTE-from-userspace-agent.md`).
- `devices`: macOS answers `/Discover` without a model in Everyone mode, so Macs show `kind: unknown`; some Apple
  devices refuse our self-signed certificate at `/Discover` (they are skipped).
