#!/usr/bin/env python3
"""omarchy-iphone-call daemon + CLI against a fake org.pipewire.Telephony (gateway and call objects laid out as
PipeWire's spa/plugins/bluez5/telephony.c does: an ObjectManager at the root for gateways, one per gateway for its
calls) and a fake notification server. pw-dump, pactl, pw-loopback and wpctl are shims that log their argv.
    dbus-run-session -- python3 -I tests/test_dbus.py
"""
import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "bt-testlib"))
from fakebus import Checker, FakeNotifications, FakeService, spin, start_daemon, stop_daemon  # noqa: E402

TOOL = os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-call")
AG, CALL, AGT = ("org.pipewire.Telephony.AudioGateway1", "org.pipewire.Telephony.Call1",
                 "org.pipewire.Telephony.AudioGatewayTransport1")
AGP = "/org/pipewire/Telephony/ag0"


def shims(d):
    os.makedirs(d, exist_ok=True)
    logf = os.path.join(d, "calls.log")
    fx = os.path.join(HERE, "fixtures")
    scripts = {
        "pw-dump": 'cat "%s/pw-dump.json"' % fx,
        "pactl": 'echo "pactl $*" >> "%s"; [ "$1" = -f ] && cat "%s/pactl-cards.json"; exit 0' % (logf, fx),
        "pw-loopback": 'echo "pw-loopback $*" >> "%s"; exec sleep 600' % logf,
        "wpctl": 'echo "wpctl $*" >> "%s"' % logf,
        "fuzzel": 'echo "555 0100"',
    }
    for name, body in scripts.items():
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n%s\n" % body)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    return logf


def main():
    t = Checker("calls/dbus")
    notes = FakeNotifications()
    tel = FakeService("org.pipewire.Telephony", object_manager_path="/org/pipewire/Telephony")
    home = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
    bindir = os.path.join(home, "bin")
    logf = shims(bindir)
    env = {"PATH": bindir + ":" + os.environ["PATH"]}
    p = start_daemon([TOOL, "daemon"], home=home, extra_env=env)
    run = lambda *a: start_daemon([TOOL] + list(a), home=home, extra_env=env)  # noqa: E731

    def cli(*a):
        q = run(*a)
        spin(lambda: q.poll() is not None, 15)
        return q.returncode, q.stdout.read()

    def calls_log():
        try:
            return open(logf).read()
        except OSError:
            return ""
    state = os.path.join(home, "run", "omarchy-iphone", "call.json")
    try:
        t.ok(spin(lambda: os.path.exists(state)), "state file written at start")
        tel.add(AGP, AG, {"Address": "AA:BB:CC:00:00:02"})
        tel.add(AGP, AGT, {"State": "idle", "Codec": 2, "RejectSCO": False}, signal=False)
        tel.add_object_manager(AGP)
        tel.handlers[(CALL, "Answer")] = lambda path, a: tel.set(path, CALL, State="active")
        tel.handlers[(CALL, "Hangup")] = lambda path, a: tel.remove(path, CALL)
        tel.add(AGP + "/call0", CALL, {"LineIdentification": "+5215512345678", "IncomingLine": "", "Name": "Mom",
                                       "Multiparty": False, "State": "incoming"})
        got = spin(lambda: notes.find("Incoming call: Mom"))
        t.ok(bool(got), "incoming call notification")
        nid, n = got[0] if got else (0, {})
        t.ok(n.get("actions") == {"answer": "Answer", "decline": "Decline"}, "Answer / Decline buttons")
        t.ok(n.get("hints", {}).get("urgency") == 2 and n.get("timeout") == 0, "critical and kept until handled")
        t.ok(spin(lambda: json.load(open(state))["state"] == "incoming"), "state file says incoming")
        t.ok("pw-loopback" not in calls_log(), "no audio routing while it only rings")
        notes.invoke(nid, "answer")
        t.ok(spin(lambda: tel.calls_of("Answer")), "Answer button -> Call1.Answer")
        got = spin(lambda: notes.find("On a call: Mom"))
        t.ok(bool(got), "in-call notification")
        nid2, n2 = got[0] if got else (0, {})
        t.ok(nid not in notes.shown, "ringing notification replaced")
        t.ok(n2.get("actions", {}).get("hangup") == "Hang up" and n2.get("actions", {}).get("mute") == "Mute",
             "Hang up / Mute buttons")
        t.ok(spin(lambda: calls_log().count("pw-loopback") == 2), "two loopbacks: caller -> speakers, mic -> phone")
        lg = calls_log()
        t.ok("set-card-profile bluez_card.AA_BB_CC_00_00_02 audio-gateway" in lg, "card switched to hands-free")
        t.ok("target.object=bluez_input.AA_BB_CC_00_00_02.1" in lg and
             "target.object=bluez_output.AA_BB_CC_00_00_02.1" in lg, "loopbacks target the iPhone's HFP nodes")
        rc, out = cli("status", "--waybar")
        w = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
        t.ok(rc == 0 and w.get("class") == "active", "status --waybar: %r" % w)
        notes.invoke(nid2, "mute")
        t.ok(spin(lambda: "wpctl set-mute 91 1" in calls_log()), "Mute -> only the call's mic loopback muted")
        t.ok(spin(lambda: notes.find("microphone muted")), "notification says muted")
        rc, out = cli("hangup")
        t.ok(rc == 0 and spin(lambda: tel.calls_of("Hangup")), "CLI hangup -> Call1.Hangup")
        t.ok(spin(lambda: not notes.find("On a call")), "notification closed when the call ends")
        t.ok(spin(lambda: "set-card-profile bluez_card.AA_BB_CC_00_00_02 a2dp-source" in calls_log()),
             "card profile restored")
        t.ok(spin(lambda: json.load(open(state))["state"] == "idle"), "state back to idle")
        rc, out = cli("dial", "+52 55 1234 5678")
        t.ok(rc == 0 and spin(lambda: tel.calls_of("Dial")) and tel.calls_of("Dial")[-1][3] == ("+525512345678",),
             "CLI dial -> AudioGateway1.Dial with a clean number")
        rc, out = cli("dial")
        t.ok(rc == 0 and tel.calls_of("Dial")[-1][3] == ("5550100",), "dial without a number asks (fuzzel)")
        rc, out = cli("dial", "not-a-number")
        t.ok(rc == 2, "dial refuses text")
        rc, out = cli("answer")
        t.ok(rc == 1 and "no incoming call" in out, "answer with nothing ringing fails cleanly: %r" % out.strip())
        tel.add(AGP + "/call1", CALL, {"LineIdentification": "555", "IncomingLine": "", "Name": "",
                                       "Multiparty": False, "State": "incoming"})
        got = spin(lambda: notes.find("Incoming call: 555"))
        t.ok(bool(got), "second incoming call")
        if got:
            notes.invoke(got[0][0], "decline")
            t.ok(spin(lambda: tel.calls_of("Hangup")[-1][0] == AGP + "/call1"), "Decline -> Call1.Hangup")
    finally:
        out = stop_daemon(p)
    t.ok("Traceback" not in out, "daemon printed no traceback")
    return t.done(out)


if __name__ == "__main__":
    sys.exit(main())
