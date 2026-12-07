#!/usr/bin/env python3
"""omarchy-iphone-pair against a fake BlueZ: discoverable window, LE advertisement, a stranger pairing (left
untrusted), the iPhone pairing (trusted, name saved), discoverable restored. dbus-run-session -- python3 -I ..."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "bt-testlib"))
from fakebus import Checker, FakeBluez, spin, start_daemon, stop_daemon  # noqa: E402

TOOL = os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-pair")


def main():
    t = Checker("pairing/dbus")
    bz = FakeBluez()
    home = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
    p = start_daemon([TOOL, "--timeout", "20"], home=home)
    try:
        t.ok(spin(lambda: bz.objects[bz.ADAPTER]["org.bluez.Adapter1"]["Discoverable"] is True),
             "adapter made discoverable")
        t.ok(spin(lambda: bz.adverts), "LE advertisement registered")
        stranger = bz.add_device("AA:BB:CC:00:00:09", "Stranger Speaker", paired=False)
        bz.set(stranger, "org.bluez.Device1", Paired=True)
        phone = bz.add_device("AA:BB:CC:00:00:02", "Rolando’s iPhone", paired=False)
        bz.set(phone, "org.bluez.Device1", Paired=True)
        spin(lambda: p.poll() is not None, 10)
    finally:
        out = stop_daemon(p) if p.poll() is None else p.stdout.read()
    t.ok(p.returncode == 0, "exit 0")
    t.ok(bz.objects[phone]["org.bluez.Device1"]["Trusted"] is True or
         any(c[0] == phone and c[2] == "Set:Trusted" for c in bz.calls), "iPhone trusted")
    t.ok(not any(c[0] == stranger and c[2] == "Set:Trusted" for c in bz.calls), "stranger not trusted")
    t.ok("not an iPhone" in out, "stranger reported")
    t.ok(bz.objects[bz.ADAPTER]["org.bluez.Adapter1"]["Discoverable"] is False, "discoverable restored to off")
    t.ok(bz.calls_of("UnregisterAdvertisement"), "LE advertisement removed")
    conf = open(os.path.join(home, ".config", "omarchy-continuity", "iphone.conf")).read()
    t.ok('IPHONE_NAME="Rolando’s iPhone"' in conf, "IPHONE_NAME saved")
    # --status and the already-paired shortcut
    bz.set(phone, "org.bluez.Device1", Trusted=True)
    p = start_daemon([TOOL, "--status"], home=home)
    spin(lambda: p.poll() is not None, 10)
    out2 = p.stdout.read()
    t.ok(p.returncode == 0 and "trusted" in out2, "--status: %s" % out2.strip())
    p = start_daemon([TOOL], home=home)
    spin(lambda: p.poll() is not None, 10)
    out3 = p.stdout.read()
    t.ok(p.returncode == 0 and "already paired" in out3, "no second pairing window when already paired")
    return t.done(out)


if __name__ == "__main__":
    sys.exit(main())
