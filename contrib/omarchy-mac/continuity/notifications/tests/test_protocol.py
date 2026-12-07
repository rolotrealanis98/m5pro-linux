#!/usr/bin/env python3
"""Pure tests for omarchy-iphone-notify: ANCS/AMS packets as Apple's specs define them. No D-Bus, no Bluetooth."""
import os
import struct
import sys
import unittest
import importlib.util
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))


def load(path, name):
    loader = SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


m = load(os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-notify"), "notify")


def ns(event, flags, cat, uid, count=1):
    return struct.pack("<BBBBI", event, flags, cat, count, uid)


def ds_notif(uid, attrs):
    out = bytearray(struct.pack("<BI", 0, uid))
    for a, v in attrs:
        v = v.encode()
        out += struct.pack("<BH", a, len(v)) + v
    return bytes(out)


def ds_app(app, name):
    v = name.encode()
    return bytes([1]) + app.encode() + b"\0" + struct.pack("<BH", 0, len(v)) + v


def frags(b, n=20):
    return [b[i:i + n] for i in range(0, len(b), n)]


ALL = lambda uid, app, title, msg, pos="", neg="Clear", sub="", date="20261207T094500": [  # noqa: E731
    (0, app), (1, title), (2, sub), (3, msg), (5, date), (6, pos), (7, neg)]


class FakeDesktop:
    def __init__(self):
        self.shown, self.closed, self.n = {}, [], 100

    def show(self, n, replaces=0):
        did = replaces or self.n
        if not replaces:
            self.n += 1
        self.shown[did] = n
        return did

    def close(self, did):
        self.closed.append(did)
        self.shown.pop(did, None)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


class Protocol(unittest.TestCase):
    def test_ns(self):
        p = m.parse_notification_source(ns(0, m.FLAG_POSITIVE | m.FLAG_NEGATIVE, 1, 0x01020304, 3))
        self.assertEqual(p, {"event": 0, "flags": 24, "category": 1, "count": 3, "uid": 0x01020304})
        self.assertIsNone(m.parse_notification_source(b"\0" * 7))

    def test_get_notification_attributes_bytes(self):
        # Spec example layout: command 0, UID LE, attr ids; Title/Subtitle/Message carry a 2-byte max length.
        b = m.build_get_notification_attributes(7)
        self.assertEqual(b[:5], bytes([0, 7, 0, 0, 0]))
        self.assertEqual(b[5:], bytes([0, 1, 128, 0, 2, 128, 0, 3, 0, 4, 5, 6, 7]))

    def test_app_and_action_bytes(self):
        self.assertEqual(m.build_get_app_attributes("com.apple.MobileSMS"), b"\x01com.apple.MobileSMS\x00\x00")
        self.assertEqual(m.build_perform_action(0x0A0B0C0D, 1), bytes([2, 0x0D, 0x0C, 0x0B, 0x0A, 1]))

    def test_ds_fragmented(self):
        req = ("notif", 5, [a for a, _ in m.NOTIF_ATTRS])
        full = ds_notif(5, ALL(5, "com.apple.MobileSMS", "Ana", "hola ñ"))
        buf = bytearray()
        for f in frags(full)[:-1]:
            buf += f
            self.assertIsNone(m.parse_data_source(buf, req))
        buf += frags(full)[-1]
        res, used = m.parse_data_source(buf, req)
        self.assertEqual(used, len(full))
        self.assertEqual(res["attrs"][1], "Ana")
        self.assertEqual(res["attrs"][3], "hola ñ")

    def test_ds_wrong_uid(self):
        with self.assertRaises(ValueError):
            m.parse_data_source(bytearray(ds_notif(9, [(0, "x")])), ("notif", 5, [0]))

    def test_date(self):
        self.assertEqual(m.parse_ancs_date("20261207T094501").minute, 45)
        self.assertIsNone(m.parse_ancs_date("bad"))

    def test_is_iphone(self):
        self.assertTrue(m.is_iphone({"Paired": True, "Name": "Rolando’s iPhone"}, ""))
        self.assertTrue(m.is_iphone({"Paired": True, "Name": "Rolando’s iPhone"}, "Rolando's iPhone"))
        self.assertFalse(m.is_iphone({"Paired": True, "Name": "Rolando’s AirPods Pro"}, ""))
        self.assertFalse(m.is_iphone({"Paired": False, "Name": "X iPhone"}, ""))
        self.assertFalse(m.is_iphone({"Paired": True, "Name": "Other iPhone"}, "Rolando's iPhone"))

    def test_settings(self):
        p = os.path.join(os.environ.get("TEST_TMP", HERE), "iphone.conf.test")
        with open(p, "w") as f:
            f.write("# c\nIPHONE_NAME=\"My iPhone\"\nSHOW_EXISTING=1\n")
        try:
            s = m.load_settings(p)
        finally:
            os.unlink(p)
        self.assertEqual(s["IPHONE_NAME"], "My iPhone")
        self.assertEqual(s["SHOW_EXISTING"], "1")
        self.assertEqual(s["ADVERTISE"], "1")


class Session(unittest.TestCase):
    def setUp(self):
        self.writes, self.desk, self.clock = [], FakeDesktop(), Clock()
        self.s = m.AncsSession(lambda b, err: self.writes.append(b), self.desk, {"SHOW_EXISTING": "0"},
                               now=self.clock)

    def feed(self, b):
        for f in frags(b):
            self.s.on_data_source(f)

    def test_message_flow_app_name_and_actions(self):
        self.s.on_notification_source(ns(0, m.FLAG_NEGATIVE, 4, 42))
        self.assertEqual(self.writes[-1], m.build_get_notification_attributes(42))
        self.feed(ds_notif(42, ALL(42, "com.apple.MobileSMS", "Ana", "hola")))
        self.assertEqual(self.writes[-1], m.build_get_app_attributes("com.apple.MobileSMS"))
        self.assertEqual(self.desk.shown, {})
        self.feed(ds_app("com.apple.MobileSMS", "Messages"))
        (did, n), = self.desk.shown.items()
        self.assertEqual((n["app_name"], n["title"], n["message"], n["negative"], n["positive"]),
                         ("Messages", "Ana", "hola", "Clear", ""))
        summary, body, actions, urgency, resident = m.notification_view(n)
        self.assertEqual((summary, body, actions, resident), ("Ana", "hola", ["negative", "Clear"], False))
        # second message from the same app: no second app request
        self.s.on_notification_source(ns(0, 0, 4, 43))
        self.feed(ds_notif(43, ALL(43, "com.apple.MobileSMS", "Ana", "<b>&")))
        self.assertEqual(len(self.desk.shown), 2)
        self.assertEqual(m.notification_view(self.desk.shown[did + 1])[1], "&lt;b&gt;&amp;")
        # desktop button -> Perform Notification Action, negative
        self.assertTrue(self.s.on_desktop_action(did, "negative"))
        self.assertEqual(self.writes[-1], bytes([2, 42, 0, 0, 0, 1]))
        # removed on the phone -> closed on the desktop
        self.s.on_notification_source(ns(2, 0, 4, 42))
        self.assertEqual(self.desk.closed, [did])

    def test_incoming_call(self):
        self.s.app_names["com.apple.mobilephone"] = "Phone"
        self.s.on_notification_source(ns(0, m.FLAG_POSITIVE | m.FLAG_NEGATIVE, 1, 7))
        self.feed(ds_notif(7, ALL(7, "com.apple.mobilephone", "Mom", "Incoming Call", pos="Accept",
                                  neg="Decline")))
        (did, n), = self.desk.shown.items()
        summary, body, actions, urgency, resident = m.notification_view(n)
        self.assertEqual(summary, "Incoming call: Mom")
        self.assertEqual(actions, ["positive", "Accept", "negative", "Decline"])
        self.assertEqual((urgency, resident), (2, True))
        self.s.on_desktop_action(did, "positive")
        self.assertEqual(self.writes[-1], bytes([2, 7, 0, 0, 0, 0]))

    def test_call_left_to_hfp(self):
        s = m.AncsSession(lambda b, err: self.writes.append(b), self.desk, {}, call_handled_elsewhere=lambda: True)
        s.on_notification_source(ns(0, 24, 1, 7))
        self.assertEqual(self.writes, [])

    def test_preexisting_skipped_unless_asked(self):
        self.s.on_notification_source(ns(0, m.FLAG_PREEXISTING, 4, 1))
        self.assertEqual(self.writes, [])
        self.s.settings["SHOW_EXISTING"] = "1"
        self.s.on_notification_source(ns(0, m.FLAG_PREEXISTING, 4, 1))
        self.assertEqual(len(self.writes), 1)

    def test_requests_are_serialized_and_recover(self):
        self.s.on_notification_source(ns(0, 0, 0, 1))
        self.s.on_notification_source(ns(0, 0, 0, 2))
        self.assertEqual(len(self.writes), 1)  # second waits for the first answer
        self.clock.t = 6.0
        self.s.tick()                          # first answer lost: move on
        self.assertEqual(self.writes[-1], m.build_get_notification_attributes(2))

    def test_removed_before_answer(self):
        self.s.app_names["a"] = "A"
        self.s.on_notification_source(ns(0, 0, 0, 1))
        self.s.on_notification_source(ns(2, 0, 0, 1))
        self.feed(ds_notif(1, ALL(1, "a", "t", "m")))
        self.assertEqual(self.desk.shown, {})

    def test_dismiss_clears_phone_when_enabled(self):
        self.s.app_names["a"] = "A"
        self.s.settings["DISMISS_CLEARS_PHONE"] = "1"
        self.s.on_notification_source(ns(0, m.FLAG_NEGATIVE, 4, 9))
        self.feed(ds_notif(9, ALL(9, "a", "t", "m")))
        did = next(iter(self.desk.shown))
        self.s.on_desktop_closed(did, 2)
        self.assertEqual(self.writes[-1], bytes([2, 9, 0, 0, 0, 1]))

    def test_cp_error_moves_on(self):
        errs = []
        s = m.AncsSession(lambda b, err: errs.append(err), self.desk, {})
        s.on_notification_source(ns(0, 0, 0, 1))
        s.on_notification_source(ns(0, 0, 0, 2))
        errs[0]("org.bluez.Error.Failed: 0xa2")
        self.assertEqual(len(errs), 2)


class Ams(unittest.TestCase):
    def test_entity_updates(self):
        c = Clock()
        st = m.AmsState(now=c)
        self.assertEqual(m.parse_entity_update(bytes([2, 2, 0]) + b"Song"), (2, 2, False, "Song"))
        st.update(*[x for i, x in enumerate(m.parse_entity_update(bytes([2, 2, 0]) + b"Song")) if i != 2])
        st.update(2, 0, "Artist")
        st.update(2, 3, "200.5")
        ch = st.update(0, 1, "1,1.0,10.0")
        self.assertEqual(ch, {"PlaybackStatus", "Rate"})
        self.assertEqual(st.playback_status(), "Playing")
        c.t = 5.0
        self.assertEqual(st.position_us(), 15_000_000)
        st.update(0, 1, "0,0.0,15.0")
        self.assertEqual(st.playback_status(), "Paused")
        self.assertEqual(st.track_no, 1)

    def test_subscriptions(self):
        self.assertEqual(m.ams_entity_subscriptions(), [bytes([2, 0, 1, 2, 3]), bytes([0, 0, 1, 2])])

    def test_icon(self):
        self.assertEqual(m.icon_for("net.whatsapp.WhatsApp", 4, lambda n: n == "internet-chat"), "internet-chat")
        self.assertEqual(m.icon_for("x.y", 6, lambda n: n == "internet-mail"), "internet-mail")
        self.assertEqual(m.icon_for("x.y", 0, lambda n: False), "smartphone")


if __name__ == "__main__":
    unittest.main(verbosity=1)
