#!/usr/bin/env python3
"""Unit tests for m5pro-fan-lead against a fake macsmc_hwmon directory. Run: python3 -I -B tests/test_fan_lead.py"""
import importlib.machinery, importlib.util, io, os, pathlib, sys, tempfile, unittest
from contextlib import redirect_stdout

HERE = pathlib.Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("m5pro_fan_lead", str(HERE.parent / "files/usr/local/sbin/m5pro-fan-lead"))
spec = importlib.util.spec_from_loader("m5pro_fan_lead", loader)
fl = importlib.util.module_from_spec(spec)
sys.modules["m5pro_fan_lead"] = fl
loader.exec_module(fl)

FAN_MIN, FAN_MAX = {1: 1350, 2: 1350}, {1: 5349, 2: 5777}
# The J716s guard channels (temp*_crit present) and one plain channel that must not count.
GUARD = ["TCMb", "TVD0", "TVDA", "TVDG", "TVDM", "TVDP", "TVDc"]


class FakeHwmon:
    def __init__(self, root, crit=True):
        self.d = pathlib.Path(root)
        (self.d / "name").write_text("macsmc_hwmon\n")
        self.idx = {}
        for i, label in enumerate(GUARD + ["TB0T"], start=1):
            self.idx[label] = i
            (self.d / f"temp{i}_label").write_text(label + "\n")
            (self.d / f"temp{i}_input").write_text("45000\n")
            if crit and label in GUARD:
                (self.d / f"temp{i}_crit").write_text("90000\n")
                (self.d / f"temp{i}_crit_hyst").write_text("80000\n")
        for n in (1, 2):
            for k, v in (("min", FAN_MIN[n]), ("max", FAN_MAX[n]), ("input", 0), ("target", 0)):
                (self.d / f"fan{n}_{k}").write_text(f"{v}\n")

    def temp(self, label, c):
        p = self.d / f"temp{self.idx[label]}_input"
        if c is None:
            p.unlink(missing_ok=True)       # unreadable: a powered-down sensor (ENODATA) reads as nothing
        else:
            p.write_text(f"{int(c * 1000)}\n")

    def target(self, n):
        return int((self.d / f"fan{n}_target").read_text())

    def refuse(self, n):
        """The driver refusing targets (the guard holds the fans): writing the file fails."""
        p = self.d / f"fan{n}_target"
        p.unlink()
        p.mkdir()

    def accept(self, n):
        p = self.d / f"fan{n}_target"
        if p.is_dir():
            p.rmdir()
        p.write_text("0\n")


class FanLeadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["M5PRO_FAN_HWMON"] = self.tmp.name
        os.environ["M5PRO_FAN_LEAD_FORCE"] = "1"
        self.addCleanup(os.environ.pop, "M5PRO_FAN_HWMON", None)
        self.addCleanup(os.environ.pop, "M5PRO_FAN_LEAD_FORCE", None)

    def lead(self, crit=True):
        self.hw = FakeHwmon(self.tmp.name, crit)
        return fl.Lead()

    def step(self, lead):
        with redirect_stdout(io.StringIO()) as out:
            lead.step()
        return out.getvalue()

    def test_cpu_only_load_ramps_the_fans(self):
        # A CPU-only load: the CPU die sensor is hot, the SoC hotspot TCMb (the GPU's) stays cool.
        lead = self.lead()
        self.hw.temp("TCMb", 50)
        self.hw.temp("TVDc", 80)
        self.step(lead)
        share = (80 - fl.START_C) / (fl.FULL_C - fl.START_C)
        for n in (1, 2):
            want = int(FAN_MIN[n] + (FAN_MAX[n] - FAN_MIN[n]) * share)
            self.assertEqual(self.hw.target(n), want)
            self.assertGreater(self.hw.target(n), FAN_MIN[n])

    def test_hottest_die_channel_wins_and_plain_channels_do_not_count(self):
        lead = self.lead()
        self.hw.temp("TB0T", 95)            # not a guard channel (no temp*_crit): ignored
        self.hw.temp("TVD0", 70)
        self.hw.temp("TVDP", 74)
        self.assertEqual(lead.temp(), 74.0)

    def test_cool_machine_leaves_the_fans_with_the_smc(self):
        lead = self.lead()
        self.step(lead)
        self.assertEqual(lead.held, {})
        self.assertEqual(self.hw.target(1), 0)
        self.assertEqual(self.hw.target(2), 0)

    def test_unreadable_channel_is_skipped(self):
        lead = self.lead()
        self.hw.temp("TVDG", None)
        self.hw.temp("TVDM", 77)
        self.assertEqual(lead.temp(), 77.0)
        for label in GUARD:
            self.hw.temp(label, None)
        self.assertIsNone(lead.temp())

    def test_no_reading_hands_the_fans_back(self):
        lead = self.lead()
        self.hw.temp("TVDc", 80)
        self.step(lead)
        self.assertTrue(lead.held)
        for label in GUARD:
            self.hw.temp(label, None)
        self.assertIn("release", self.step(lead))
        self.assertEqual(lead.held, {})
        self.assertEqual(self.hw.target(1), 0)

    def test_tcmb_alone_without_guard_channels(self):
        lead = self.lead(crit=False)
        self.assertEqual([pathlib.Path(p).name for p in lead.dies], ["temp1_input"])
        self.hw.temp("TVDc", 95)            # not watched on such a kernel
        self.hw.temp("TCMb", 66)
        self.assertEqual(lead.temp(), 66.0)

    def test_refused_targets_while_the_guard_holds_then_take_over(self):
        lead = self.lead()
        self.hw.temp("TVDA", 92)
        self.hw.refuse(1)
        self.hw.refuse(2)
        first = self.step(lead)
        self.assertEqual(lead.held, {})
        self.assertEqual(first.count("target"), 1)      # logged once, not once per fan and tick
        lead.last_write = 0.0
        self.assertNotIn("target", self.step(lead).replace("predicted", ""))
        # The guard released at 80 C with the fans still near their maximum: the lead takes over from there.
        self.hw.accept(1)
        self.hw.accept(2)
        self.hw.temp("TVDA", 79)
        (self.hw.d / "fan1_input").write_text("5300\n")
        (self.hw.d / "fan2_input").write_text("5700\n")
        self.step(lead)
        self.assertEqual(set(lead.held), {1, 2})
        self.assertGreaterEqual(self.hw.target(1), 5300)  # never below the speed the guard left them at
        self.assertGreaterEqual(self.hw.target(2), 5700)

    def test_release_after_hold_below_release_temperature(self):
        lead = self.lead()
        self.hw.temp("TVDc", 80)
        self.step(lead)
        self.assertTrue(lead.held)
        for label in GUARD:
            self.hw.temp(label, 50)
        lead.ema = None
        lead.hist = []
        self.step(lead)
        self.assertTrue(lead.held)                       # cool, but not yet for HOLD_S
        lead.cool_since -= fl.HOLD_S
        self.assertIn("release", self.step(lead))
        self.assertEqual(lead.held, {})
        self.assertEqual(self.hw.target(1), 0)
        self.assertEqual(self.hw.target(2), 0)


if __name__ == "__main__":
    unittest.main()
