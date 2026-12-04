#!/usr/bin/env python3
"""Offline tests for m5pro-liveness on a fake root. python3 -I -B tests/test_liveness.py"""
import importlib.machinery, importlib.util, io, json, os, sys, tempfile, time, unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))


class T(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.root = os.path.join(self.t, "root")
        for d in ("proc/sys/kernel/random", "proc/sys/kernel", "dev", "etc/m5pro", "var/lib"):
            os.makedirs(os.path.join(self.root, d), exist_ok=True)
        for f in ("proc/sysrq-trigger", "dev/kmsg", "proc/sys/kernel/sysrq"):
            open(os.path.join(self.root, f), "w").close()
        open(os.path.join(self.root, "proc/sys/kernel/random/boot_id"), "w").write("boot-abc\n")
        os.environ["M5LV_ROOT"] = self.root
        os.environ["M5LV_CONF"] = os.path.join(self.root, "etc/m5pro/liveness.conf")
        os.environ.pop("NOTIFY_SOCKET", None)
        ld = importlib.machinery.SourceFileLoader("lv", os.path.join(HERE, "..", "m5pro-liveness"))
        sp = importlib.util.spec_from_loader("lv", ld)
        self.m = importlib.util.module_from_spec(sp)
        ld.exec_module(self.m)
        self.m._dstate_seen.clear()

    def conf(self, text):
        open(self.m.CONF, "w").write(text)

    def sysrq(self):
        return open(os.path.join(self.root, "proc/sysrq-trigger")).read()

    def test_probes_pass_on_a_healthy_fake_root(self):
        self.conf("SYSTEMD_PROBE=0\n")
        out = io.StringIO()
        with redirect_stdout(out):
            rc = self.m.run(once=True)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("io", out.getvalue())

    def test_io_probe_fails_when_the_fs_cannot_be_written(self):
        open(os.path.join(self.root, "var/lib/m5pro-liveness"), "w").write("a file where the dir should be")
        self.conf("SYSTEMD_PROBE=0\n")
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                rc = self.m.run(once=True)
        except OSError:
            rc = 1
        self.assertEqual(rc, 1)

    def test_with_timeout_detects_a_blocked_probe(self):
        t0 = time.time()
        ok, v = self.m.with_timeout(lambda: time.sleep(5), 1)
        self.assertFalse(ok); self.assertLess(time.time() - t0, 2); self.assertIn("no answer", v)

    def test_dstate_needs_sustained_tasks(self):
        for pid in (101, 102, 103):
            os.makedirs(os.path.join(self.root, "proc", str(pid)))
            open(os.path.join(self.root, "proc", str(pid), "stat"), "w").write("%d (x) D 1 1 1 0 0 0 0 0 0 0 0 0 0 0 20 0 1 0 555 0 0\n" % pid)
        c = dict(self.m.DEF, DSTATE_SECONDS="0", DSTATE_TASKS="3")
        self.assertEqual(self.m.probe_dstate(c), (False, 3))
        c2 = dict(c, DSTATE_SECONDS="9999")
        self.m._dstate_seen.clear()
        self.assertEqual(self.m.probe_dstate(c2), (True, 0))

    def test_dry_run_logs_and_does_not_touch_sysrq(self):
        self.conf("ACTION=log\n")
        self.assertEqual(self.m.run(simulate="io"), "logged")
        self.assertEqual(self.sysrq(), "")

    def test_armed_panic_dumps_evidence_then_crashes_once(self):
        self.conf("ACTION=panic\nSTATE=/var/lib/m5-crashlog\n")
        self.assertEqual(self.m.run(simulate="io"), "acted")
        s = self.sysrq()
        self.assertEqual(s, "c")                       # last write wins in a plain file; w and l were written before it
        rec = json.load(open(os.path.join(self.root, "var/lib/m5-crashlog/liveness-last.json")))
        self.assertEqual((rec["check"], rec["action"], rec["boot_id"]), ("io", "panic", "boot-abc"))
        self.assertEqual(open(os.path.join(self.root, "proc/sys/kernel/sysrq")).read(), "8")
        self.assertEqual(self.m.run(simulate="io"), "acted")   # simulate bypasses the gap on purpose
        c = dict(self.m.conf(), ACTION="panic")
        self.assertEqual(self.m.act(c, "io", 130), "gap")       # a real decision inside MIN_GAP does not repeat

    def test_pause_file_suspends_decisions(self):
        self.conf("ACTION=panic\nGRACE=0\nFAIL_SECONDS=0\nINTERVAL=0.1\nSYSTEMD_PROBE=0\nDSTATE_PROBE=0\nPAUSE_FILE=/pause\n")
        open(os.path.join(self.root, "pause"), "w").close()
        open(os.path.join(self.root, "var/lib/m5pro-liveness"), "w").write("not a dir")
        import threading
        th = threading.Thread(target=self.m.run, daemon=True)
        th.start()
        time.sleep(1.2)
        self.assertEqual(self.sysrq(), "")


if __name__ == "__main__":
    unittest.main(verbosity=1)
