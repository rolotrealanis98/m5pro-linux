#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""First light of the N1 firmware's soft AP (ACI interface 4) through centauri's debugfs "aci".

Needs the n1-modes kernel ("let the ACI probe reach the soft AP interface") and root, aci_debug on
(aci-probe.py enable). Nothing here touches wlan0: the kernel refuses every command on interface 0
except read-only queries, and on interface 4 everything but configure/start/stop, interface
configuration and status, and AciApDisconnectClient.

  ap-probe.py build  [START OPTIONS]      print the StartInterface payload and its checks; sends nothing
  ap-probe.py configure MAC               AciConfigureInterface (1) on interface 4 with MAC
  ap-probe.py start  [START OPTIONS]      AciStartInterface (2) on interface 4
  ap-probe.py stop                        AciStopInterface (3) on interface 4
  ap-probe.py status                      AciGetInterfaceStatus (20) on interface 4
  ap-probe.py stations                    AciGetInterfaceConfiguration (13) on 4; TLV 0xf705 = clients
  ap-probe.py kick MAC [REASON]           AciApDisconnectClient (0x130000), reason 3 by default
  ap-probe.py events                      the firmware events for interface 4 from aci_events

  START OPTIONS: --ssid NAME (default j716s-ap-test) --chan N (default 6) [--band 2|5]
                 [--auth open|sae|psk] [--pass PASSWORD] [--hidden] [--interval TU] [--dtim N]

What macOS 27.3 sends (ACIHotspotAdapter::startInterface, WLANACIAdapter 0x180a08b2c):
  prefix  u8 4 (interface type), AciChannelData {primary channel, band (0 2.4, 1 5, 2 6 GHz) |
          width << 2 (0 = 20 MHz), center (0 at 20 MHz), 0} (Apple80211ChannelToACI 0x180a12374)
  0xf708  49 bytes: SSID[32], SSID length @32, bit 0 @33 hidden, u16 3000 @34, u16 beacon interval
          @36, auth @38 (3 for SAE and SAE/PSK, else 0), DTIM @39, a state byte @40 (0 here),
          cipher @41 (4 CCMP), AKM bitmap u32 @42 (0x10 PSK, 0x100 SAE, 0x110 both), 4 @46 for
          WPA2-PSK only, 1 @47 for SAE with H2E (0 here), a byte @48 (0 here). Open: 38-48 zero.
  0x139   u16 n + n bytes: the password, only when there is one (the same TLV the station's SAE
          connect uses). Whether the firmware takes a WPA2 passphrase here or wants a PMK is
          not known: "sae" is the macOS-exact form, "psk" is the open question.
Reply status 0 = taken. The firmware builds the beacon and runs the handshakes itself; events
0x80000009 (client connected, MAC @0x18) and 0x8000000a (client gone, reason @0x18, MAC @0x1a)
name interface 4. No data path: a client associates but gets no traffic (no rings for if 4).
"""
import os
import struct
import sys

PHY = os.environ.get("ACI_PHY", "phy0")
DBG = f"/sys/kernel/debug/ieee80211/{PHY}"
ACI, EVENTS = f"{DBG}/aci", f"{DBG}/aci_events"
IF_AP = 4
CONFIGURE, START, STOP, GETCONF, STATUS, KICK = 0x1, 0x2, 0x3, 0xD, 0x14, 0x130000
CHANNELS = {2: set(range(1, 14)), 5: {36, 40, 44, 48, 149, 153, 157, 161, 165}}
AP_EVENTS = {0x80000008: "ApPeerAssociated", 0x80000009: "ApPeerConnected",
             0x8000000A: "ApPeerDisconn", 0x8000000B: "ApInterfaceStopped",
             0x80000033: "ApPeerConnectionStart", 0x80000034: "ApChannelSwitchComplete",
             0x80000054: "LphsSmTransition"}


def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def aci(cmd, payload=b""):
    req = struct.pack("<BBHI", IF_AP, 0, 0, cmd) + payload
    try:
        fd = os.open(ACI, os.O_RDWR)
    except OSError as e:
        die(f"{ACI}: {e} (kernel without the probe, or not root)")
    try:
        os.write(fd, req)
        os.lseek(fd, 0, os.SEEK_SET)
        res = os.read(fd, 8 + 4096)
    except OSError as e:
        die(f"command {cmd:#x} on interface 4: {e.strerror}"
            + (" (aci_debug off, or a kernel without interface 4)" if e.errno == 1 else ""))
    finally:
        os.close(fd)
    ret, status, size = struct.unpack_from("<iHH", res)
    reply = res[8:8 + size]
    print(f"command {cmd:#x}: result {ret} firmware status {status} reply {len(reply)} bytes")
    for i in range(0, len(reply), 32):
        print(f"  {i:04x}: {reply[i:i + 32].hex()}")
    return ret, status, reply


def mac_bytes(text):
    b = bytes.fromhex(text.replace(":", ""))
    if len(b) != 6:
        die(f"bad MAC {text}")
    return b


def start_options(args):
    o = {"ssid": "j716s-ap-test", "chan": 6, "band": None, "auth": "open", "pass": None,
         "hidden": False, "interval": 100, "dtim": 2}
    it = iter(args)
    for a in it:
        if a == "--hidden":
            o["hidden"] = True
        elif a in ("--ssid", "--auth", "--pass"):
            o[a[2:]] = next(it)
        elif a in ("--chan", "--band", "--interval", "--dtim"):
            o[a[2:]] = int(next(it))
        else:
            die(f"unknown option {a}")
    if o["band"] is None:
        o["band"] = 2 if o["chan"] <= 14 else 5
    return o


def start_payload(o):
    problems = []
    ssid = o["ssid"].encode()
    if not 1 <= len(ssid) <= 32:
        problems.append("SSID must be 1-32 bytes (macOS refuses more than 32)")
    if o["band"] not in CHANNELS or o["chan"] not in CHANNELS[o["band"]]:
        problems.append(f"channel {o['chan']} on {o['band']} GHz: use 1-13, or a non-DFS 5 GHz channel")
    if o["auth"] not in ("open", "sae", "psk"):
        problems.append("--auth is open, sae or psk")
    pw = (o["pass"] or "").encode()
    if o["auth"] == "open" and pw:
        problems.append("an open network takes no --pass")
    if o["auth"] != "open" and not 8 <= len(pw) <= 63:
        problems.append("--pass must be 8-63 characters")
    if not 20 <= o["interval"] <= 1000 or not 1 <= o["dtim"] <= 255:
        problems.append("beacon interval 20-1000 TU, DTIM 1-255")

    band = {2: 0, 5: 1}.get(o["band"], 0)
    prefix = bytes([IF_AP, o["chan"] & 0xFF, band, 0, 0])
    v = bytearray(49)
    v[0:len(ssid[:32])] = ssid[:32]
    v[32] = min(len(ssid), 32)
    v[33] = 1 if o["hidden"] else 0
    struct.pack_into("<HH", v, 34, 3000, o["interval"])
    v[39] = o["dtim"]
    if o["auth"] == "sae":
        v[38], v[41] = 3, 4
        struct.pack_into("<I", v, 42, 0x100)
    elif o["auth"] == "psk":
        v[41], v[46] = 4, 4
        struct.pack_into("<I", v, 42, 0x10)
    payload = prefix + struct.pack("<HH", 0xF708, 49) + bytes(v)
    if pw:
        payload += struct.pack("<HHH", 0x139, 2 + len(pw), len(pw)) + pw
    return payload, problems


def show_payload(payload, problems):
    print(f"StartInterface on interface 4, {len(payload)} bytes after the 24-byte header")
    print(f"  prefix {payload[:5].hex()}")
    pos = 5
    while pos + 4 <= len(payload):
        tag, n = struct.unpack_from("<HH", payload, pos)
        print(f"  {tag:#06x}/{n}: {payload[pos + 4:pos + 4 + n].hex()}")
        pos += 4 + n
    for p in problems:
        print(f"  PROBLEM: {p}")
    if not problems:
        print("  checks: fine (lengths and values as macOS builds them)")


def events():
    try:
        lines = open(EVENTS).read().splitlines()
    except OSError as e:
        die(f"{EVENTS}: {e}")
    for line in lines:
        f = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
        if f.get("if") != "4":
            continue
        eid = int(f.get("id", "0"), 16)
        data = bytes.fromhex(f.get("data", ""))
        extra = ""
        if eid == 0x80000009 and len(data) >= 6:
            extra = " client " + data[:6].hex(":")
        elif eid == 0x8000000A and len(data) >= 8:
            extra = f" reason {struct.unpack_from('<H', data)[0]} client {data[2:8].hex(':')}"
        print(f"{line.split()[0]} {AP_EVENTS.get(eid, hex(eid))} status={f.get('status')}{extra}")


def main(argv):
    if not argv:
        die(__doc__)
    op, args = argv[0], argv[1:]
    if op in ("build", "start"):
        payload, problems = start_payload(start_options(args))
        show_payload(payload, problems)
        if op == "start":
            if problems:
                die("not sent")
            aci(START, payload)
    elif op == "configure" and len(args) == 1:
        aci(CONFIGURE, mac_bytes(args[0]))
    elif op == "stop":
        aci(STOP)
    elif op == "status":
        aci(STATUS)
    elif op == "stations":
        ret, status, reply = aci(GETCONF)
        pos = 0
        while pos + 4 <= len(reply):
            tag, n = struct.unpack_from("<HH", reply, pos)
            if tag == 0xF705:
                for i in range(0, n - n % 10, 10):
                    e = reply[pos + 4 + i:pos + 14 + i]
                    print(f"  client {e[:6].hex(':')} {e[6:].hex()}")
            pos += 4 + n
    elif op == "kick" and args:
        reason = int(args[1], 0) if len(args) > 1 else 3
        aci(KICK, mac_bytes(args[0]) + struct.pack("<H", reason))
    elif op == "events":
        events()
    else:
        die(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
