#!/usr/bin/env python3
"""Offline tests: autopsy verdicts on a fake root, ship -> receiver over loopback. python3 -I -B tests/test_crashlog.py"""
import importlib.machinery, importlib.util, json, os, socket, stat, sys, tempfile, threading, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    ld = importlib.machinery.SourceFileLoader(name, os.path.join(HERE, "..", name))
    sp = importlib.util.spec_from_loader(name, ld)
    m = importlib.util.module_from_spec(sp)
    ld.exec_module(m)
    return m


class T(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.root = os.path.join(self.t, "root")
        for d in ("proc/device-tree/chosen", "proc/sys/kernel/random", "var/lib/m5-crashlog", "etc", "dev"):
            os.makedirs(os.path.join(self.root, d))
        self.jc = os.path.join(self.t, "journalctl")
        os.environ["M5CL_ROOT"] = self.root
        os.environ["M5CL_JOURNALCTL"] = self.jc
        self.m = load("m5-crashlog")
        self.m.ROOT, self.m.JOURNALCTL = self.root, self.jc
        self.m.STATE, self.m.CONF = self.root + "/var/lib/m5-crashlog", self.root + "/etc/m5-crashlog.conf"
        self.w("proc/sys/kernel/random/boot_id", "bootid-1234\n")
        self.w("proc/sys/kernel/osrelease", "7.3.0-test\n")
        self.w("proc/uptime", "100.0 90.0\n")

    def w(self, rel, text):
        with open(os.path.join(self.root, rel), "w") as f:
            f.write(text)

    def journal(self, lines):
        with open(self.jc, "w") as f:
            f.write("#!/bin/sh\ncat <<'EOF'\n" + "\n".join(lines) + "\nEOF\n")
        os.chmod(self.jc, 0o755)

    def scenario(self, slot, pmu, lines):
        self.w("proc/device-tree/chosen/m5pro,boot-slot", slot)
        self.w("proc/device-tree/chosen/m5pro,pmu-scrpad", pmu)
        self.journal(lines)
        return self.m.autopsy()

    CLEAN = ["2026-11-24T05:01:34-06:00 m5pro systemd[1]: Stopping x", "2026-11-24T05:01:36-06:00 m5pro systemd-journald[364]: Journal stopped"]
    FROZE = ["2026-11-24T05:01:30-06:00 m5pro kernel: nvme nvme0: I/O timeout", "2026-11-24T05:01:31-06:00 m5pro hyprland[9]: tick"]

    def test_clean_with_stale_stage(self):
        a = self.scenario("primary", "300034", self.CLEAN)
        self.assertEqual(a["verdict"], "CLEAN"); self.assertTrue(a["notes"])

    def test_froze_after_network(self):
        a = self.scenario("fallback-after-failure", "300134", self.FROZE)
        self.assertEqual(a["verdict"], "FROZE"); self.assertIn("after the network came up", a["why"])

    def test_froze_in_kernel(self):
        a = self.scenario("fallback-after-failure", "300130", self.FROZE)
        self.assertEqual(a["verdict"], "FROZE"); self.assertIn("kernel or the initramfs", a["why"])

    def test_counted_restart(self):
        a = self.scenario("fallback-after-failure", "300100", self.CLEAN)
        self.assertEqual(a["verdict"], "COUNTED-RESTART")

    def test_panic_from_journal(self):
        a = self.scenario("fallback-after-failure", "300133", self.FROZE + ["2026-11-24T05:01:32-06:00 m5pro kernel: Kernel panic - not syncing: x"])
        self.assertEqual(a["verdict"], "PANIC")

    def test_abrupt_without_counted_failure(self):
        a = self.scenario("primary", "300000", self.FROZE)
        self.assertEqual(a["verdict"], "ABRUPT-END")

    def test_no_journal(self):
        a = self.scenario("primary", "300000", [])
        self.assertEqual(a["verdict"], "UNKNOWN")

    def test_liveness_reset_wins(self):
        self.w("var/lib/m5-crashlog/liveness-last.json", json.dumps({"boot_id": "older", "action": "panic", "check": "io", "seconds": 130}))
        a = self.scenario("fallback-after-failure", "300135", self.FROZE)
        self.assertEqual(a["verdict"], "LIVENESS-RESET")

    def test_write_spools_only_non_clean(self):
        self.scenario("primary", "300000", self.CLEAN)
        self.m.cmd_autopsy(True)
        self.assertEqual(os.listdir(self.m.STATE + "/spool"), [])
        self.scenario("fallback-after-failure", "300134", self.FROZE)
        self.m.cmd_autopsy(True)
        self.assertEqual(len(os.listdir(self.m.STATE + "/spool")), 1)
        self.assertTrue(os.path.exists(self.m.STATE + "/last-autopsy.txt"))

    def test_ship_to_receiver(self):
        rc = load("m5-crashlog-recv")
        d = os.path.join(self.t, "recv")
        os.makedirs(d)
        srv = rc.S(("127.0.0.1", 0), rc.H)
        srv.dir, srv.state = d, {}
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.scenario("fallback-after-failure", "300134", self.FROZE)
        self.m.cmd_autopsy(True)
        self.w("etc/m5-crashlog.conf", 'RECEIVERS="127.0.0.1:%d"\n' % port)
        self.w("dev/kmsg", "6,101,5000,-;first kernel line\n6,102,5001,-;second kernel line\n")
        self.w("proc/loadavg", "0.1 0.2 0.3 1/100 5\n")
        rcode = self.m.cmd_ship(once=True)
        time.sleep(0.5)
        srv.shutdown()
        logs = [f for f in os.listdir(d) if f.endswith(".log")]
        self.assertEqual(len(logs), 1)
        txt = open(os.path.join(d, logs[0])).read()
        self.assertIn("K first kernel line", txt); self.assertIn("K second kernel line", txt); self.assertIn("REPORT", txt)
        self.assertEqual(len(os.listdir(os.path.join(d, "reports"))), 1)
        self.assertEqual(os.listdir(self.m.STATE + "/spool"), [])          # acked and removed
        self.assertEqual(rcode, 0)

    def test_ship_without_receiver_returns(self):
        self.assertEqual(self.m.cmd_ship(once=True), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
