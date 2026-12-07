#!/usr/bin/env python3
"""omarchy-iphone-notify against a fake BlueZ (an iPhone answering ANCS/AMS as Apple's specs describe), a fake
notification server and a fake PipeWire telephony service, all on a private bus. Run with:
    dbus-run-session -- python3 -I tests/test_dbus.py
"""
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "bt-testlib"))
from fakebus import (Checker, FakeBluez, FakeNotifications, FakeService, GLib, Gio, spin,  # noqa: E402
                     start_daemon, stop_daemon)

DAEMON = os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-notify")
ANCS, NS, CP, DS = ("7905f431-b5ce-4e99-a40f-4b1e122d00d0", "9fbf120d-6301-42d9-8c58-25e699a21dbd",
                    "69d1d8f3-45e1-49a8-9821-9bbdfdaad9d9", "22eac6e9-24d6-4bb5-be44-b36ace7c7bfb")
AMS, RC, EU, EA = ("89d3502b-0f36-433a-8ef4-c502ad55f8dc", "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2",
                   "2f7cabce-808d-411f-9a0c-bb92ba96c102", "c6b2f38c-23ab-46d8-a6ab-a3a870bbd5d7")


class FakeIphone:
    """The iPhone's side of ANCS: answers Control Point commands on the Data Source, 20-byte fragments."""

    def __init__(self, bz, chars):
        self.bz, self.c = bz, chars
        self.notifs = {}   # uid -> {attr: str}
        self.apps = {"com.apple.MobileSMS": "Messages", "com.apple.mobilephone": "Phone"}
        self.actions = []
        bz.write_handlers[chars[CP]] = self.on_cp

    def post(self, uid, cat, flags, attrs, event=0):
        self.notifs[uid] = attrs
        self.bz.notify_value(self.c[NS], struct.pack("<BBBBI", event, flags, cat, 1, uid))

    def remove(self, uid):
        self.bz.notify_value(self.c[NS], struct.pack("<BBBBI", 2, 0, 0, 0, uid))

    def on_cp(self, data, opts):
        cmd = data[0]
        if cmd == 0:
            uid = struct.unpack_from("<I", data, 1)[0]
            ids, i = [], 5
            while i < len(data):
                ids.append(data[i])
                i += 3 if data[i] in (1, 2, 3) else 1
            out = bytearray(data[:5])
            for a in ids:
                v = self.notifs[uid].get(a, "").encode()
                out += struct.pack("<BH", a, len(v)) + v
        elif cmd == 1:
            app = data[1:data.index(0, 1)].decode()
            v = self.apps.get(app, app).encode()
            out = bytearray(data[:data.index(0, 1) + 1]) + struct.pack("<BH", 0, len(v)) + v
        elif cmd == 2:
            self.actions.append((struct.unpack_from("<I", data, 1)[0], data[5]))
            return
        else:
            return
        chunks = [bytes(out[i:i + 20]) for i in range(0, len(out), 20)]

        def send():
            if chunks:
                self.bz.notify_value(self.c[DS], chunks.pop(0))
                return True
            return False
        GLib.timeout_add(2, send)


def main():
    t = Checker("notifications/dbus")
    bz = FakeBluez()
    notes = FakeNotifications()
    bz.add_device("AA:BB:CC:00:00:01", "Someone’s AirPods", paired=True, connected=True, resolved=True)
    dev = bz.add_device("AA:BB:CC:00:00:02", "Rolando’s iPhone", connected=True, resolved=True)
    ancs = bz.add_gatt(dev, 0x10, ANCS, [(NS, ["notify"]), (CP, ["write"]), (DS, ["notify"])])
    ams = bz.add_gatt(dev, 0x20, AMS, [(RC, ["write", "notify"]), (EU, ["write", "notify"]),
                                      (EA, ["read", "write"])])
    phone = FakeIphone(bz, ancs)
    home = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
    p = start_daemon([DAEMON], home=home)
    log = ""
    try:
        t.ok(spin(lambda: bz.adverts), "registers an LE advertisement")
        # what the advertisement says
        sender = [c for c in bz.calls_of("RegisterAdvertisement")][0]
        t.ok(sender[3][0] == "/org/omarchy/continuity/ancs_adv", "advertisement object path")
        started = lambda: {c[0] for c in bz.calls_of("StartNotify")}  # noqa: E731
        t.ok(spin(lambda: {ancs[NS], ancs[DS], ams[EU], ams[RC]} <= started()),
             "subscribes to ANCS Notification/Data Source and AMS Entity Update/Remote Command")
        ds_first = [c[0] for c in bz.calls_of("StartNotify")]
        t.ok(ds_first.index(ancs[DS]) < ds_first.index(ancs[NS]), "Data Source subscribed before Notification Source")
        eu_writes = lambda: [bytes(c[3][0]) for c in bz.calls_of("WriteValue") if c[0] == ams[EU]]  # noqa: E731
        t.ok(spin(lambda: len(eu_writes()) == 2) and eu_writes() == [bytes([2, 0, 1, 2, 3]), bytes([0, 0, 1, 2])],
             "AMS entity subscriptions written (track, player)")
        t.ok(not [c for c in bz.calls if "dev_AA_BB_CC_00_00_01" in c[0]], "no call to any other device")

        # a message
        phone.post(1, 4, 16, {0: "com.apple.MobileSMS", 1: "Ana", 3: "¿Comemos a las 2? <3", 5: "20261207T094500",
                              7: "Clear"})
        got = spin(lambda: notes.find("Ana"))
        t.ok(bool(got), "message shown on the desktop")
        if got:
            nid, n = got[0]
            t.ok(n["app"] == "Messages (iPhone)", "app name from Get App Attributes: %r" % n["app"])
            t.ok(n["body"] == "¿Comemos a las 2? &lt;3", "body escaped for markup: %r" % n["body"])
            t.ok(n["actions"] == {"negative": "Clear"}, "Clear button from the negative action label")
            notes.invoke(nid, "negative")
            t.ok(spin(lambda: (1, 1) in phone.actions), "Clear button -> Perform Notification Action (negative)")
            phone.remove(1)
            t.ok(spin(lambda: nid in notes.closed), "removed on the iPhone -> closed on the desktop")

        # pre-existing notifications stay off the desktop
        before = len(notes.shown)
        phone.post(2, 4, 4, {0: "com.apple.MobileSMS", 1: "Old", 3: "old message"})
        spin(lambda: False, 0.5)
        t.ok(len(notes.shown) == before and not notes.find("Old"), "pre-existing notification not shown")

        # an incoming call with Accept / Decline
        phone.post(3, 1, 2 | 8 | 16, {0: "com.apple.mobilephone", 1: "Mom", 3: "Incoming Call", 6: "Accept",
                                      7: "Decline"})
        got = spin(lambda: notes.find("Incoming call: Mom"))
        t.ok(bool(got), "incoming call shown")
        if got:
            nid, n = got[0]
            t.ok(n["actions"] == {"positive": "Accept", "negative": "Decline"}, "Accept / Decline buttons")
            t.ok(n["hints"].get("urgency") == 2 and n["hints"].get("resident") is True and n["timeout"] == 0,
                 "call notification is critical, resident, no timeout")
            notes.invoke(nid, "positive")
            t.ok(spin(lambda: (3, 0) in phone.actions), "Accept -> Perform Notification Action (positive)")

        # with the hands-free link up, calls are left to omarchy-iphone-calls
        tel = FakeService("org.pipewire.Telephony", object_manager_path="/org/pipewire/Telephony")
        tel.add("/org/pipewire/Telephony/ag0", "org.pipewire.Telephony.AudioGateway1", {"Address": "x"})
        phone.post(4, 1, 24, {0: "com.apple.mobilephone", 1: "Dad", 6: "Accept", 7: "Decline"})
        spin(lambda: False, 0.5)
        t.ok(not notes.find("Dad"), "incoming call not duplicated when HFP shows it")

        # AMS -> MPRIS
        bz.notify_value(ams[EU], bytes([2, 2, 0]) + "Canción".encode())
        bz.notify_value(ams[EU], bytes([2, 0, 0]) + b"Artist")
        bz.notify_value(ams[EU], bytes([2, 3, 0]) + b"215.0")
        bz.notify_value(ams[EU], bytes([0, 1, 0]) + b"1,1.0,12.5")
        ses = Gio.bus_get_sync(Gio.BusType.SESSION, None)

        def mpris(prop):
            try:
                r = ses.call_sync("org.mpris.MediaPlayer2.iphone", "/org/mpris/MediaPlayer2",
                                  "org.freedesktop.DBus.Properties", "Get",
                                  GLib.Variant("(ss)", ("org.mpris.MediaPlayer2.Player", prop)), None,
                                  Gio.DBusCallFlags.NONE, 1000, None)
                return r.unpack()[0]
            except GLib.Error:
                return None
        t.ok(spin(lambda: mpris("PlaybackStatus") == "Playing"), "MPRIS PlaybackStatus Playing")
        md = mpris("Metadata") or {}
        t.ok(md.get("xesam:title") == "Canción" and md.get("xesam:artist") == ["Artist"]
             and md.get("mpris:length") == 215000000, "MPRIS metadata: %r" % md)
        ses.call_sync("org.mpris.MediaPlayer2.iphone", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                      "PlayPause", None, None, Gio.DBusCallFlags.NONE, 1000, None)
        rc_writes = lambda: [bytes(c[3][0]) for c in bz.calls_of("WriteValue") if c[0] == ams[RC]]  # noqa: E731
        t.ok(spin(lambda: bytes([2]) in rc_writes()), "MPRIS PlayPause -> AMS TogglePlayPause")
        ses.call_sync("org.mpris.MediaPlayer2.iphone", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
                      "Next", None, None, Gio.DBusCallFlags.NONE, 1000, None)
        t.ok(spin(lambda: bytes([3]) in rc_writes()), "MPRIS Next -> AMS NextTrack")

        # the iPhone leaves: MPRIS player goes away
        bz.set(dev, "org.bluez.Device1", Connected=False, ServicesResolved=False)
        bz.set(dev, "org.bluez.Bearer.LE1", Connected=False)
        t.ok(spin(lambda: mpris("PlaybackStatus") is None), "MPRIS player removed on disconnect")
        t.ok(spin(lambda: bz.calls_of("Connect", "org.bluez.Bearer.LE1")),
             "asks BlueZ for the iPhone's LE link (Bearer.LE1.Connect)")
    finally:
        log = stop_daemon(p)
    t.ok("Traceback" not in log, "daemon printed no traceback")
    return t.done(log)


if __name__ == "__main__":
    sys.exit(main())
