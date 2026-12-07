#!/usr/bin/env python3
"""omarchy-iphone-hotspot and the menu block, against fake nmcli / bluetoothctl / notify-send (no network change).
Runs anywhere with bash and python3:  python3 -I tests/test_hotspot.py"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ITEM = os.path.join(HERE, "..")
TOOL = os.path.join(ITEM, "files", "usr", "local", "bin", "omarchy-iphone-hotspot")
MENU_SH = os.path.join(ITEM, "menu", "install-menu.sh")

FAKE_NMCLI = r'''#!/usr/bin/env python3
import json, os, sys
D = os.environ["FAKE"]
st = json.load(open(os.path.join(D, "state.json")))
a = sys.argv[1:]
open(os.path.join(D, "log"), "a").write(" ".join(a) + "\n")
def save(): json.dump(st, open(os.path.join(D, "state.json"), "w"))
def esc(s): return s.replace(":", "\\:")
def kv(args):
    return {args[i]: args[i + 1] for i in range(0, len(args) - 1, 2)}
if a[:4] == ["-t", "-f", "NAME,TYPE", "connection"]:
    names = st["active"] if "--active" in a else [p["name"] for p in st["profiles"]]
    for p in st["profiles"]:
        if p["name"] in names: print("%s:%s" % (esc(p["name"]), p["type"]))
elif a[0] == "-g" and a[2:4] == ["connection", "show"]:
    p = next((p for p in st["profiles"] if p["name"] == a[4]), None)
    if p is None: sys.exit(10)
    print(p.get(a[1], ""))
elif a[:3] == ["device", "wifi", "rescan"]:
    pass
elif a[:4] == ["-t", "-f", "SSID", "device"]:
    for s in st["visible"]: print(esc(s))
elif a[:3] == ["connection", "up", "id"]:
    if a[3] in st.get("fail", []): sys.exit(4)
    st["active"].append(a[3]); save()
elif a[:3] == ["connection", "down", "id"]:
    st["active"].remove(a[3]); save()
elif a[:2] == ["connection", "add"]:
    o = kv(a[2:])
    p = {"name": o["con-name"], "type": {"wifi": "802-11-wireless"}.get(o["type"], o["type"])}
    if "ssid" in o: p["802-11-wireless.ssid"] = o["ssid"]
    if "bluetooth.bdaddr" in o: p["bluetooth.bdaddr"] = o["bluetooth.bdaddr"]
    p["added"] = o
    st["profiles"].append(p); save()
elif a[:3] == ["connection", "modify", "id"]:
    p = next(p for p in st["profiles"] if p["name"] == a[3]); p["modified"] = kv(a[4:]); save()
else:
    sys.exit(2)
'''


class Hotspot(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
        self.bin = os.path.join(self.d, "bin")
        os.makedirs(self.bin)
        for name, body in {"nmcli": FAKE_NMCLI,
                           "bluetoothctl": '#!/bin/sh\n[ "$1 $2" = "devices Paired" ] && cat "$FAKE/paired"\nexit 0\n',
                           "notify-send": '#!/bin/sh\necho "notify $*" >> "$FAKE/log"\n',
                           "sleep": "#!/bin/sh\nexit 0\n"}.items():
            p = os.path.join(self.bin, name)
            open(p, "w").write(body)
            os.chmod(p, 0o755)
        self.state({"profiles": [{"name": "Taylando", "type": "802-11-wireless", "802-11-wireless.ssid": "Taylando"},
                                 {"name": "bt-hotspot", "type": "bluetooth", "bluetooth.bdaddr": "AA:BB:CC:00:00:02"}],
                    "active": ["Taylando"], "visible": ["Taylando", "Neighbour"]})
        open(os.path.join(self.d, "paired"), "w").write(
            "Device 40:B3:FA:00:00:01 Rolando’s AirPods Pro\nDevice AA:BB:CC:00:00:02 Rolando’s iPhone\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def state(self, st=None):
        p = os.path.join(self.d, "state.json")
        if st is not None:
            json.dump(st, open(p, "w"))
        return json.load(open(p))

    def run_tool(self, *args, inp=None):
        env = {"PATH": self.bin + ":" + os.environ["PATH"], "FAKE": self.d, "HOME": self.d,
               "XDG_CONFIG_HOME": os.path.join(self.d, "cfg"), "HOTSPOT_WIFI_WAIT": "1"}
        r = subprocess.run(["bash", TOOL] + list(args), env=env, capture_output=True, text=True, input=inp)
        return r.returncode, r.stdout + r.stderr

    def log(self):
        return open(os.path.join(self.d, "log")).read()

    def test_bluetooth_fallback_reuses_existing_profile(self):
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 0, out)
        self.assertIn("connection up id bt-hotspot", self.log())
        self.assertIn("Connected over Bluetooth", out)
        self.assertIn("no saved Wi-Fi password", out)

    def test_wifi_first_when_saved_and_in_range(self):
        st = self.state()
        st["profiles"].append({"name": "iPhone hotspot", "type": "802-11-wireless",
                               "802-11-wireless.ssid": "Rolando’s iPhone"})
        st["visible"].append("Rolando’s iPhone")
        self.state(st)
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 0, out)
        self.assertIn("connection up id iPhone hotspot", self.log())
        self.assertNotIn("up id bt-hotspot", self.log())
        rc, out = self.run_tool("status", "--json")
        self.assertEqual(json.loads(out.strip().splitlines()[-1]),
                         {"connected": True, "via": "wifi", "connection": "iPhone hotspot"})
        rc, out = self.run_tool("disconnect")
        self.assertIn("connection down id iPhone hotspot", self.log())

    def test_wifi_out_of_range_goes_bluetooth(self):
        st = self.state()
        st["profiles"].append({"name": "iPhone hotspot", "type": "802-11-wireless",
                               "802-11-wireless.ssid": "Rolando’s iPhone"})
        self.state(st)
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 0, out)
        self.assertIn("not in range", out)
        self.assertIn("connection up id bt-hotspot", self.log())

    def test_creates_bluetooth_profile_when_missing(self):
        st = self.state()
        st["profiles"] = [p for p in st["profiles"] if p["name"] != "bt-hotspot"]
        self.state(st)
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 0, out)
        added = [p for p in self.state()["profiles"] if p["name"] == "iPhone hotspot (Bluetooth)"][0]["added"]
        self.assertEqual((added["bt-type"], added["bluetooth.bdaddr"], added["connection.autoconnect"]),
                         ("panu", "AA:BB:CC:00:00:02", "no"))

    def test_hotspot_off_on_the_iphone(self):
        st = self.state()
        st["fail"] = ["bt-hotspot"]
        self.state(st)
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 1)
        self.assertIn("Allow Others to Join", out)

    def test_no_iphone(self):
        open(os.path.join(self.d, "paired"), "w").write("Device 40:B3:FA:00:00:01 Rolando’s AirPods Pro\n")
        rc, out = self.run_tool("connect")
        self.assertEqual(rc, 1)
        self.assertIn("omarchy-iphone-pair", out)

    def test_set_password(self):
        rc, out = self.run_tool("set-password", inp="short\n")
        self.assertEqual(rc, 1)
        rc, out = self.run_tool("set-password", inp="correct horse\n")
        self.assertEqual(rc, 0, out)
        p = [p for p in self.state()["profiles"] if p["name"] == "iPhone hotspot"][0]
        self.assertEqual(p["added"]["ssid"], "Rolando’s iPhone")
        self.assertEqual(p["added"]["wifi-sec.psk"], "correct horse")
        self.assertEqual(p["added"]["connection.autoconnect"], "no")
        rc, out = self.run_tool("set-password", inp="another one\n")
        self.assertEqual(self.state()["profiles"][-1]["modified"]["wifi-sec.psk"], "another one")

    def test_configured_name_wins(self):
        os.makedirs(os.path.join(self.d, "cfg", "omarchy-continuity"))
        open(os.path.join(self.d, "cfg", "omarchy-continuity", "iphone.conf"), "w").write('HOTSPOT_SSID="Work Phone"\n')
        rc, out = self.run_tool("set-password", inp="12345678\n")
        self.assertEqual(self.state()["profiles"][-1]["added"]["ssid"], "Work Phone")


def jsonc(s):
    return json.loads(re.sub(r"(?m)^\s*//[^\n]*$", "", s))


SAMPLE = '''{
  // Extend the Quickshell Omarchy menu with JSONC.
  "system.reboot-windows": {"icon":"x","label":"Reboot to Windows","action":"true"}
,
  // >>> omarchy-airdrop-ui (other work): keep
  "trigger.airdrop.panel": {"icon":"y","label":"AirDrop: panel","action":"true"}
  // <<< omarchy-airdrop-ui
}
'''


class Menu(unittest.TestCase):
    def run_menu(self, f, *a):
        r = subprocess.run(["bash", MENU_SH, "--file", f] + list(a), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_install_idempotent_and_remove(self):
        d = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
        try:
            f = os.path.join(d, "omarchy-menu.jsonc")
            open(f, "w").write(SAMPLE)
            self.run_menu(f)
            self.run_menu(f)
            s = open(f).read()
            self.assertEqual(s.count(">>> omarchy-continuity"), 1)
            m = jsonc(s)
            self.assertIn("trigger.iphone.hotspot", m)
            self.assertIn("trigger.airdrop.panel", m)
            self.assertEqual(m["trigger.iphone.hotspot"]["action"], "omarchy-iphone-hotspot connect")
            self.assertEqual(m["setup.network.iphone-hotspot"]["target"], "trigger.iphone")
            self.assertTrue(os.path.exists(f + ".before-continuity"))
            self.run_menu(f, "--remove")
            self.assertEqual(jsonc(open(f).read()), jsonc(SAMPLE))
            open(f, "w").write("{\n}\n")
            self.run_menu(f)
            self.assertIn("trigger.iphone", jsonc(open(f).read()))
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=1)
