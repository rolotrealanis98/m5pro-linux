# SPDX-License-Identifier: MIT
"""Unit tests for the AirPlay receiver (airplay.py, the multi-service mDNS responder, the daemon's airplay mode).

  python3 -m unittest discover -s tests        (from the item folder)
No root, no AWDL, no UxPlay: UxPlay's /info is played by a local fake server, the process and AWDL are fakes.
"""
import os
import plistlib
import pwd
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files", "usr", "local", "lib", "omarchy-airdrop"))

from omarchy_airdrop import airplay, awdl, config, daemon, mdns  # noqa: E402

# UxPlay 1.73.7's own records (GET /info?txtAirPlay&txtRAOP on the MacBook, -pin -h265, 2026-12-07)
TXT_AIRPLAY = ["deviceid=4e:59:13:dc:be:f1", "features=0x5A7FFEE6,0x400", "pw=true", "flags=0x4", "model=AppleTV3,2",
               "pk=829e5f2f6a443c8cc0a9c3ab5b733a6ba7eea870d7d3bcddf1d8ad4dbe8ab1b1",
               "pi=2e388006-13ba-4041-9a67-25dd4a43d536", "srcvers=220.68", "vv=2"]
TXT_RAOP = ["ch=2", "cn=0,1,2,3", "da=true", "et=0,3,5", "vv=2", "ft=0x5A7FFEE6,0x400", "am=AppleTV3,2", "md=0,1,2",
            "rhd=5.6.0.0", "pw=true", "sr=44100", "ss=16", "sv=false", "tp=UDP", "txtvers=1", "sf=0x4", "vs=220.68",
            "vn=65537", "pk=829e5f2f6a443c8cc0a9c3ab5b733a6ba7eea870d7d3bcddf1d8ad4dbe8ab1b1"]


def query(*questions):
    q = struct.pack(">HHHHHH", 0, 0, len(questions), 0, 0, 0)
    for name, qtype in questions:
        q += mdns.encode_name(name) + struct.pack(">HH", qtype, 1)
    return q


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


class ResponderTests(unittest.TestCase):
    def responder(self):
        r = mdns.Responder("awdl0", host="omarchy-ap-012345", services=airplay.services(
            "Rolo's TV 2.0", "4e:59:13:dc:be:f1", 7000, TXT_AIRPLAY, TXT_RAOP))
        r._addr = lambda: mdns.eui64_ll("02:00:00:00:00:01")
        return r

    def test_airplay_ptr_answer(self):
        r = self.responder()
        want, qu = r.wants(query((airplay.AIRPLAY_STYPE, mdns.T_PTR)))
        self.assertEqual(want, {("ptr", 0)})
        self.assertFalse(qu)
        recs = mdns.parse_records(r.build(want))
        by = {(t, n): v for n, t, v, _ttl in recs}
        self.assertEqual(by[(mdns.T_PTR, "_airplay._tcp.local")], "Rolo's TV 2.0._airplay._tcp.local")
        self.assertEqual(by[(mdns.T_SRV, "rolo's tv 2.0._airplay._tcp.local")], (7000, "omarchy-ap-012345.local"))
        self.assertEqual(by[(mdns.T_TXT, "rolo's tv 2.0._airplay._tcp.local")], TXT_AIRPLAY)
        self.assertEqual(by[(mdns.T_AAAA, "omarchy-ap-012345.local")], "fe80::ff:fe00:1")
        self.assertFalse(any(n.endswith("_raop._tcp.local") for n, _t, _v, _ttl in recs))

    def test_instance_with_dots_is_one_label(self):
        r = self.responder()
        pkt = r.build({("srv", 1)})
        # the SRV owner name: "4E5913DCBEF1@Rolo's TV 2.0" is one label, then _raop, _tcp, local
        label = b"4E5913DCBEF1@Rolo's TV 2.0"
        self.assertIn(bytes([len(label)]) + label + b"\x05_raop\x04_tcp\x05local\x00", pkt)

    def test_srv_and_txt_questions_per_service(self):
        r = self.responder()
        sname = "4E5913DCBEF1@Rolo's TV 2.0._raop._tcp.local"
        # a question name read back from the wire joins labels with "."; the instance's own dot then matches too
        want, _ = r.wants(query((sname, mdns.T_SRV), (sname, mdns.T_TXT), ("omarchy-ap-012345.local", mdns.T_AAAA)))
        self.assertEqual(want, {("srv", 1), ("txt", 1), "aaaa"})
        recs = mdns.parse_records(r.build(want))
        self.assertIn(mdns.T_TXT, {t for _n, t, _v, _ttl in recs})
        txt = [v for _n, t, v, _ttl in recs if t == mdns.T_TXT][0]
        self.assertEqual(txt, TXT_RAOP)

    def test_announce_and_goodbye_cover_both(self):
        r = self.responder()
        recs = mdns.parse_records(r.build(r.announce_set()))
        self.assertEqual(sorted(n for n, t, _v, _ttl in recs if t == mdns.T_PTR),
                         ["_airplay._tcp.local", "_raop._tcp.local"])
        bye = mdns.parse_records(r.build(r.announce_set(), ttl=0))
        self.assertEqual({ttl for _n, t, _v, ttl in bye if t == mdns.T_PTR}, {0})

    def test_unrelated_and_airdrop_queries_ignored(self):
        r = self.responder()
        self.assertEqual(r.wants(query((mdns.STYPE, mdns.T_PTR)))[0], set())
        self.assertEqual(r.wants(query(("_companion-link._tcp.local", mdns.T_PTR)))[0], set())

    def test_txt_helpers(self):
        self.assertEqual(mdns.txt_items(mdns.txt_rdata(TXT_RAOP)), TXT_RAOP)
        self.assertEqual(mdns.txt_rdata([]), b"\0")
        self.assertEqual(mdns.txt_items(b"\0"), [])


class FakeInfoServer:
    """UxPlay's /info answer: TXT blobs only when the request has no CSeq (as 1.73.7 does)."""

    def __init__(self, with_txt=True):
        self.s = socket.socket()
        self.s.bind(("127.0.0.1", 0))
        self.s.listen(4)
        self.port = self.s.getsockname()[1]
        self.with_txt, self.requests = with_txt, []
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            req = b""
            while b"\r\n\r\n" not in req:
                req += c.recv(4096)
            self.requests.append(req)
            p = {"name": "m5pro Linux", "deviceID": "4e:59:13:dc:be:f1"}
            if self.with_txt and b"CSeq" not in req:
                p["txtAirPlay"] = mdns.txt_rdata(TXT_AIRPLAY)
                p["txtRAOP"] = mdns.txt_rdata(TXT_RAOP)
            body = plistlib.dumps(p, fmt=plistlib.FMT_BINARY)
            c.sendall(b"RTSP/1.0 200 OK\r\nContent-Type: application/x-apple-binary-plist\r\nServer: AirTunes/220.68\r\n"
                      + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            c.close()

    def close(self):
        self.s.close()


class AirPlayHelperTests(unittest.TestCase):
    def test_info_txt(self):
        srv = FakeInfoServer()
        self.addCleanup(srv.close)
        ap, ra = airplay.info_txt(srv.port)
        self.assertEqual((ap, ra), (TXT_AIRPLAY, TXT_RAOP))
        self.assertTrue(srv.requests[0].startswith(b"GET /info?txtAirPlay&txtRAOP RTSP/1.0\r\n"))
        self.assertNotIn(b"CSeq", srv.requests[0])

    def test_info_without_txt(self):
        srv = FakeInfoServer(with_txt=False)
        self.addCleanup(srv.close)
        with self.assertRaises(airplay.AirPlayError):
            airplay.info_txt(srv.port)

    def test_device_mac(self):
        m = airplay.device_mac("38de8edef2d0")
        self.assertEqual(m, airplay.device_mac("38de8edef2d0"))
        self.assertNotEqual(m, airplay.device_mac("38de8edef2d1"))
        first = int(m[:2], 16)
        self.assertEqual(first & 0x03, 0x02, "locally administered unicast")

    def test_ports(self):
        self.assertEqual(airplay.parse_ports("7100,7000,7001"), (7100, 7000, 7001))
        self.assertEqual(airplay.parse_ports("7100"), (7100, 7101, 7102))
        for bad in ("7000,7000,7001", "80,81,82", "7000,7001"):
            with self.assertRaises(ValueError):
                airplay.parse_ports(bad)

    def test_argv(self):
        cfg = dict(config.DEFAULTS)
        a = airplay.uxplay_argv(cfg, "m5pro Linux", "4e:59:13:dc:be:f1", "random", True, "/home/u")
        self.assertEqual(a[:3], ["uxplay", "-n", "m5pro Linux"])
        self.assertIn("-nh", a)
        self.assertEqual(a[a.index("-p") + 1:a.index("-p") + 3], ["tcp", "7100,7000,7001"])
        i = a.index("-pin")
        self.assertEqual(a[i + 1], "-reg")                       # random pin: no digits after -pin
        self.assertEqual(a[i + 2], "/home/u/.config/omarchy-airdrop/airplay.register")
        self.assertNotIn("-ble", a)
        self.assertIn("-h265", a)
        self.assertEqual(a[a.index("-vs") + 1], "waylandsink")
        b = airplay.uxplay_argv(dict(cfg, airplay_args="-vs waylandsink -fps 60", airplay_h265="no"), "n", "m",
                                "1234", False, "/h")
        self.assertEqual(b[b.index("-pin") + 1], "1234")
        self.assertIn("-ble", b)
        self.assertNotIn("-h265", b)
        self.assertEqual(b[-4:], ["-vs", "waylandsink", "-fps", "60"])
        c = airplay.uxplay_argv(cfg, "n", "m", None, True, "/h")
        self.assertNotIn("-pin", c)
        self.assertNotIn("-reg", c)

    def test_services(self):
        ap, ra = airplay.services("m5pro Linux", "4e:59:13:dc:be:f1", 7000, TXT_AIRPLAY, TXT_RAOP)
        self.assertEqual(ap.sname, "m5pro Linux._airplay._tcp.local")
        self.assertEqual(ra.sname, "4E5913DCBEF1@m5pro Linux._raop._tcp.local")
        self.assertEqual((ap.port, ra.port), (7000, 7000))

    def test_parse_lines(self):
        self.assertEqual(airplay.parse_line(
            "connection request from Rolando’s Mac Studio M2 (Mac14,14) with deviceID = 22:A8:99:A5:F0:53"),
            {"type": "request", "name": "Rolando’s Mac Studio M2", "model": "Mac14,14",
             "deviceid": "22:A8:99:A5:F0:53"})
        self.assertEqual(airplay.parse_line('*** CLIENT MUST NOW ENTER PIN = "0427" AS AIRPLAY PASSWORD'),
                         {"type": "pin", "pin": "0427"})
        self.assertEqual(airplay.parse_line("Accepted IPv6 client on socket 35, port 7000")["family"], "IPv6")
        self.assertEqual(airplay.parse_line("Connection closed on socket 35"), {"type": "closed"})
        self.assertEqual(airplay.parse_line("***ERROR lost connection with client (network problem?)"),
                         {"type": "lost"})
        self.assertIsNone(airplay.parse_line("using network ports UDP 7100 7000 7001 TCP 7100 7000 7001"))

    def test_peers_from_ss(self):
        out = ("0 0 [fe80::ec01:79ff:fed9:96aa]%awdl0:7000 [fe80::cc1f:42ff:fee8:6e]:51234\n"
               "0 0 [::ffff:192.168.1.42]:7000 [::ffff:192.168.1.20]:50000\n"
               "0 0 [::1]:7000 [::1]:40000\n"
               "0 0 192.168.1.42:7000 192.168.1.20:50001\n")
        p = airplay.peers(7000, ss_output=out)
        self.assertEqual(p, [{"addr": "fe80::cc1f:42ff:fee8:6e", "iface": "awdl0", "via": "awdl"},
                             {"addr": "192.168.1.20", "iface": None, "via": "lan"}])


class FakeUx:
    instances = []

    def __init__(self, argv, pw, env, on_event, on_exit):
        self.argv, self.env, self.on_event, self.on_exit = argv, env, on_event, on_exit
        self.started = self.stopped = 0
        self.tail = []
        FakeUx.instances.append(self)

    def start(self):
        self.started += 1

    def alive(self):
        return self.started > self.stopped

    def stop(self):
        self.stopped = self.started


class FakeAwdl:
    name, iface, does_neighbours = "fake", "lo", True

    def __init__(self, fail=False, sink_error=None):
        self.fail, self.up, self.stops = fail, False, 0
        self.sink_calls, self.sink_error = [], sink_error

    def set_airplay(self, on):
        self.sink_calls.append((on, self.up))
        if self.sink_error:
            raise awdl.AwdlError(self.sink_error)
        return {"airplay": on, "dps_flags": 0x8F43 if on else 0x8B03}

    def start(self):
        if self.fail:
            raise awdl.AwdlError("no AWDL here")
        self.up = True

    def stop(self):
        self.up = False
        self.stops += 1

    def running(self):
        return self.up

    def status(self):
        return {}

    def peers(self):
        return []

    def tick(self):
        pass


class FakeResponder:
    def __init__(self, iface, host=None, services=None, name=None, **kw):
        self.iface, self.host, self.services, self.started, self.stopped = iface, host, services, False, False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


@unittest.skipUnless(shutil.which("openssl"), "the daemon makes its certificate with the openssl command")
class DaemonAirPlayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        run, state = os.path.join(self.tmp.name, "run"), os.path.join(self.tmp.name, "state")
        os.makedirs(run)
        patches = [mock.patch.object(config, k, v) for k, v in (
            ("RUN_DIR", run), ("STATE_DIR", state), ("STATE_FILE", os.path.join(run, "state.json")),
            ("SOCKET", os.path.join(run, "control.sock")))]
        FakeUx.instances = []
        self.peers = []
        self.awdl = FakeAwdl()
        patches += [mock.patch.object(airplay, "UxPlay", FakeUx),
                    mock.patch.object(airplay, "wait_for_info", lambda port, alive, timeout=10: (TXT_AIRPLAY, TXT_RAOP)),
                    mock.patch.object(airplay, "session_env", lambda pw: {"HOME": pw.pw_dir}),
                    mock.patch.object(airplay, "peers", lambda port: list(self.peers)),
                    mock.patch.object(awdl, "select_backend", lambda cfg: self.awdl),
                    mock.patch.object(mdns, "Responder", FakeResponder),
                    mock.patch.object(daemon.ble, "stop", lambda *a, **k: True)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.cfg = config.load(os.path.join(self.tmp.name, "no-such.conf"))
        self.cfg["user"] = pwd.getpwuid(os.getuid()).pw_name
        self.d = daemon.Daemon(self.cfg)
        self.events = []
        self.d.emit = lambda ev, orig=self.d.emit: (self.events.append(ev), orig(ev))

    def test_on_off(self):
        self.d.airplay_on()
        ap = self.d.state["airplay"]
        self.assertEqual((ap["mode"], ap["status"], ap["awdl"], ap["lan"], ap["port"]), ("on", "ready", True, True, 7000))
        self.assertIn("airplay", self.d.holders)
        r = self.d.ap_responder
        self.assertTrue(r.started)
        self.assertEqual([s.sname for s in r.services], ["m5pro Linux._airplay._tcp.local",
                                                         airplay.device_mac(self.d.instance).replace(":", "").upper()
                                                         + "@m5pro Linux._raop._tcp.local"])
        ux = FakeUx.instances[0]
        self.assertIn("-pin", ux.argv)
        self.assertNotIn("DBUS_SYSTEM_BUS_ADDRESS", ux.env)
        self.d.airplay_on()                                     # on again: no second UxPlay
        self.assertEqual(len(FakeUx.instances), 1)
        self.d.airplay_off()
        self.assertEqual(self.d.state["airplay"]["mode"], "off")
        self.assertTrue(r.stopped)
        self.assertFalse(ux.alive())
        self.assertEqual(self.awdl.stops, 1)
        self.assertNotIn("airplay", self.d.holders)

    def test_off_lets_a_connected_sender_hear_the_close(self):
        """With a sender connected, AWDL stays up a moment after UxPlay stops (its FIN/RST go out over awdl0)."""
        self.d.airplay_on()
        order = []
        ux = FakeUx.instances[0]
        stop, release = ux.stop, self.d.awdl_release
        with mock.patch.object(ux, "stop", lambda *a, **k: (order.append("ux"), stop(*a, **k))), \
             mock.patch.object(self.d, "awdl_release", lambda who: (order.append("awdl"), release(who))), \
             mock.patch.object(daemon.time, "sleep", lambda s: order.append(("sleep", s))):
            self.d.airplay_set(peers=[{"addr": "fe80::1", "iface": "awdl0", "via": "awdl"}], status="streaming")
            self.d.airplay_off()
        self.assertEqual(order, ["ux", ("sleep", daemon.AIRPLAY_LINGER), "awdl"])

    def test_awdl_sink_flags_on_and_off(self):
        self.d.airplay_on()
        self.assertEqual(self.awdl.sink_calls, [(True, True)])
        self.assertEqual((self.d.state["airplay"]["sink"], self.d.state["airplay"]["dps_flags"]), (True, 0x8F43))
        self.d.airplay_off()
        self.assertEqual(self.awdl.sink_calls, [(True, True), (False, True)])     # flags off before AWDL stops
        self.assertEqual(self.awdl.stops, 1)
        self.assertFalse(self.d.state["airplay"]["sink"])

    def test_awdl_sink_flags_unsupported_kernel(self):
        self.awdl.sink_error = "centauri_awdl command 6: Operation not supported"
        self.d.airplay_on()                                     # AirPlay still comes up (LAN + AWDL records)
        ap = self.d.state["airplay"]
        self.assertEqual((ap["mode"], ap["status"], ap["awdl"], ap["sink"]), ("on", "ready", True, False))
        self.d.airplay_off()
        self.assertEqual(self.awdl.stops, 1)

    def test_kernel_state_v2_attrs(self):
        a = {awdl.A_RUNNING: b"\1", awdl.A_AIRPLAY: b"\1", awdl.A_DPS_FLAGS: (0x8F43).to_bytes(2, "little"),
             awdl.A_FOLLOW: bytes.fromhex("1234fca68e9e"), awdl.A_SEQUENCE: bytes([6] * 16)}
        st = awdl.KernelBackend._state(a)
        self.assertEqual((st["airplay"], st["dps_flags"], st["follow"], st["sequence"]),
                         (True, 0x8F43, "12:34:fc:a6:8e:9e", [6] * 16))

    def test_lan_only_when_awdl_fails(self):
        self.awdl = FakeAwdl(fail=True)
        self.d.airplay_on()
        ap = self.d.state["airplay"]
        self.assertEqual((ap["mode"], ap["awdl"], ap["lan"]), ("on", False, True))
        self.assertIn("no peer-to-peer AirPlay", ap["error"])
        self.assertIsNone(self.d.ap_responder)

    def test_awdl_only_needs_awdl(self):
        self.cfg["airplay_lan"] = "no"
        self.awdl = FakeAwdl(fail=True)
        with self.assertRaises(awdl.AwdlError):
            self.d.airplay_on()
        self.assertEqual(self.d.state["airplay"]["mode"], "off")
        self.assertFalse(FakeUx.instances[0].alive())

    def test_awdl_only_hides_from_avahi(self):
        self.cfg["airplay_lan"] = "no"
        self.d.airplay_on()
        ux = FakeUx.instances[0]
        self.assertEqual(ux.env["DBUS_SYSTEM_BUS_ADDRESS"], "unix:path=/nonexistent")
        self.assertIn("-ble", ux.argv)
        self.assertEqual((self.d.state["airplay"]["awdl"], self.d.state["airplay"]["lan"]), (True, False))

    def test_suspend_turns_it_off(self):
        self.d.airplay_on()
        self.d.suspend("system suspend")
        self.assertEqual(self.d.state["airplay"]["mode"], "off")
        self.assertFalse(self.awdl.up)

    def test_pin_and_client_events(self):
        self.d.airplay_on()
        ux = FakeUx.instances[0]
        ux.on_event({"type": "request", "name": "iPhone", "model": "iPhone17,1", "deviceid": "AA"})
        ux.on_event({"type": "pin", "pin": "0427"})
        self.assertEqual(self.d.state["airplay"]["pin"], "0427")
        pin_ev = [e for e in self.events if e.get("event") == "airplay_pin"][0]
        self.assertEqual((pin_ev["pin"], pin_ev["client"]["name"]), ("0427", "iPhone"))

    def test_tick_streaming_and_idle_off(self):
        self.cfg["airplay_idle_minutes"] = "1"
        self.d.airplay_on()
        self.peers = [{"addr": "fe80::1", "iface": "awdl0", "via": "awdl"}]
        self.d.airplay_tick()
        self.assertEqual(self.d.state["airplay"]["status"], "streaming")
        self.peers = []
        self.d.airplay_tick()
        self.assertEqual(self.d.state["airplay"]["status"], "ready")
        self.d.state["airplay"]["idle_until"] = time.time() - 1
        self.d.airplay_tick()
        self.assertEqual(self.d.state["airplay"]["mode"], "off")

    def test_exit_restarts_then_gives_up(self):
        self.d.airplay_on()
        ux = FakeUx.instances[0]
        for i in range(daemon.AIRPLAY_RESTARTS):
            ux.stop()
            ux.on_exit(1)
            self.assertTrue(wait_for(lambda: ux.alive()), f"not restarted after exit {i + 1}")
        ux.stop()
        ux.on_exit(1)
        self.assertTrue(wait_for(lambda: self.d.state["airplay"]["mode"] == "off"))
        self.assertIn("UxPlay exited", self.d.state["airplay"]["error"])

    def test_control_command(self):
        replies = []
        ctl = daemon.Control.__new__(daemon.Control)
        ctl.d = self.d
        ctl.handle("airplay", {"cmd": "airplay", "on": True, "minutes": 5}, 0, replies.append, None)
        self.assertEqual(replies[-1]["state"]["airplay"]["idle_minutes"], 5)
        ctl.handle("airplay", {"cmd": "airplay", "on": False}, 0, replies.append, None)
        self.assertEqual(replies[-1]["state"]["airplay"]["mode"], "off")


if __name__ == "__main__":
    unittest.main()
