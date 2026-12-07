#!/usr/bin/env python3
"""Pure tests for omarchy-iphone-call: numbers, call views, bar JSON, and audio routing against PipeWire
pw-dump / pactl JSON shaped like a real HFP Hands-Free link (fixtures/)."""
import importlib.util
import json
import os
import subprocess
import unittest
from importlib.machinery import SourceFileLoader

HERE = os.path.dirname(os.path.abspath(__file__))


def load(path, name):
    loader = SourceFileLoader(name, path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


m = load(os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-call"), "call")
PW = open(os.path.join(HERE, "fixtures", "pw-dump.json")).read()
CARDS = open(os.path.join(HERE, "fixtures", "pactl-cards.json")).read()


class FakeProc:
    def __init__(self, argv):
        self.argv, self.terminated = argv, False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


class Runner:
    def __init__(self):
        self.calls, self.procs = [], []

    def run(self, argv, **kw):
        self.calls.append(argv)
        out = {"pw-dump": PW, "pactl": CARDS if argv[1:4] == ["-f", "json", "list"] else ""}.get(argv[0], "")
        return subprocess.CompletedProcess(argv, 0, out, "")

    def popen(self, argv, **kw):
        p = FakeProc(argv)
        self.procs.append(p)
        return p


class Logic(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(m.clean_number("+52 (55) 1234-5678"), "+525512345678")
        self.assertEqual(m.clean_number("*31#,123"), "*31#,123")
        self.assertIsNone(m.clean_number("call mom"))
        self.assertIsNone(m.clean_number(""))
        self.assertIsNone(m.clean_number("1" * 81))

    def test_views(self):
        inc = {"/ag0/call0": {"State": "incoming", "LineIdentification": "+5215512345678", "Name": "Mom"}}
        key, summary, body, actions, urg = m.view(inc, {})
        self.assertEqual(summary, "Incoming call: Mom (+5215512345678)")
        self.assertEqual(actions, ["answer", "Answer", "decline", "Decline"])
        self.assertEqual(urg, 2)
        act = {"/ag0/call0": {"State": "active", "LineIdentification": "555"}}
        key, summary, body, actions, urg = m.view(act, {"/ag0/call0": 0}, muted=True, audio_here=False)
        self.assertEqual(summary, "On a call: 555")
        self.assertIn("microphone muted", body)
        self.assertEqual(actions, ["hangup", "Hang up", "mute", "Unmute", "audio-here", "Audio on this Mac"])
        both = dict(act)
        both["/ag0/call1"] = {"State": "waiting", "LineIdentification": "777"}
        self.assertEqual(m.view(both, {})[1], "Call waiting: 777")
        self.assertEqual(m.view({"/c": {"State": "alerting", "LineIdentification": "1"}}, {})[3],
                         ["hangup", "Hang up"])
        self.assertIsNone(m.view({}, {}))

    def test_status_and_waybar(self):
        self.assertEqual(m.status_json({}, {}), {"state": "idle"})
        st = m.status_json({"/c": {"State": "active", "LineIdentification": "555", "Name": ""}}, {"/c": 100.0})
        self.assertEqual((st["state"], st["number"], st["since"]), ("active", "555", 100.0))
        w = m.waybar(st)
        self.assertEqual(w["class"], "active")
        self.assertRegex(w["text"], r"^\d+:\d\d$")
        self.assertEqual(m.waybar({"state": "idle"})["text"], "")


class AudioRouting(unittest.TestCase):
    def test_start_stop(self):
        r = Runner()
        a = m.Audio(run=r.run, popen=r.popen)
        self.assertEqual(a.hfp_nodes("aa:bb:cc:00:00:02"),
                         ("bluez_input.AA_BB_CC_00_00_02.1", "bluez_output.AA_BB_CC_00_00_02.1"))
        self.assertTrue(a.start("AA:BB:CC:00:00:02"))
        self.assertIn(["pactl", "set-card-profile", "bluez_card.AA_BB_CC_00_00_02", "audio-gateway"], r.calls)
        rx, tx = r.procs
        self.assertTrue(any("target.object=bluez_input.AA_BB_CC_00_00_02.1" in x for x in rx.argv))
        self.assertTrue(any("media.role=Communication" in x for x in rx.argv))
        self.assertTrue(any("target.object=bluez_output.AA_BB_CC_00_00_02.1" in x for x in tx.argv))
        self.assertTrue(a.start("AA:BB:CC:00:00:02"))  # idempotent
        self.assertEqual(len(r.procs), 2)
        self.assertTrue(a.set_mute(True))
        self.assertIn(["wpctl", "set-mute", "91", "1"], r.calls)
        a.stop()
        self.assertTrue(rx.terminated and tx.terminated)
        self.assertEqual(r.calls[-1], ["pactl", "set-card-profile", "bluez_card.AA_BB_CC_00_00_02", "a2dp-source"])

    def test_no_nodes_yet(self):
        r = Runner()
        r.run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "[]", "")
        a = m.Audio(run=r.run, popen=r.popen)
        self.assertFalse(a.start("AA:BB:CC:00:00:02"))
        self.assertEqual(r.procs, [])

    def test_other_devices_ignored(self):
        r = Runner()
        a = m.Audio(run=r.run, popen=r.popen)
        self.assertEqual(a.hfp_nodes("40:B3:FA:00:00:01"), (None, None))  # AirPods: A2DP only, never touched


if __name__ == "__main__":
    unittest.main(verbosity=1)
