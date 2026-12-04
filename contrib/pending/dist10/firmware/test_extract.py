#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for m5pro-extract-firmware.py. Synthetic data only: no Apple binary, no serial, no ECID, no real calibration.

  python3 -I contrib/pending/dist10/firmware/test_extract.py

The script is compared with the two implementations it ports when they are reachable (skipped otherwise):
the installer engine's Engine/overlay/src/omarchy_n1.py and omarchy_als.py (set OMARCHY_MAC_INSTALLER to a
checkout of omarchy-mac-installer, default /Volumes/m5pro/wt/omarchy-mac-installer-j716s) and
contrib/pending/wireless/aurora-n1/w3/mk-ftab-w3.py in this repository (the hand tool that produced the file
the J716s's N1 trained with).
"""
import argparse
import contextlib
import hashlib
import importlib.util
import io
import os
import pathlib
import plistlib
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "m5pro-extract-firmware.py"
REPO = HERE.parents[3]
INSTALLER = pathlib.Path(os.environ.get("OMARCHY_MAC_INSTALLER", "/Volumes/m5pro/wt/omarchy-mac-installer-j716s"))
MK_FTAB = REPO / "contrib/pending/wireless/aurora-n1/w3/mk-ftab-w3.py"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


x = load("m5pro_extract_firmware", SCRIPT)


def engine(name):
    path = INSTALLER / "Engine/overlay/src" / (name + ".py")
    if not path.is_file():
        return None
    return load("engine_" + name, path)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def bundle(self, name="bundle", **changes):
        return x.synthetic_bundle(str(self.base / name), **changes)

    def host(self, bundle=None, als=True, **fake):
        bundle = bundle or self.bundle()
        return x.FakeHost(bundle, x.synthetic_als() if als is True else als, **fake)


class SelfTest(Base):
    def test_the_builtin_self_test_passes(self):
        count, _ = x.self_test()
        self.assertGreaterEqual(count, 30)

    def test_the_self_test_runs_from_the_command_line_on_any_mac(self):
        done = subprocess.run([sys.executable, "-I", str(SCRIPT), "--self-test"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("checks passed (synthetic data only", done.stdout)


class Outputs(Base):
    def test_the_layout_is_the_vendorfw_one_with_matching_hashes(self):
        files, extras, notes = x.build_outputs(self.host())
        self.assertEqual(sorted(files), ["apple/aop-als-cal.bin", "apple/centauri/j716s-ftab.bin"])
        self.assertEqual(sorted(extras), ["firmware.tar", "firmware.tar.sha256", "manifest.txt", "source.txt"])
        for line in extras["manifest.txt"].decode().splitlines():
            kind, name, label, digest = line.split()
            self.assertEqual((kind, label), ("FILE", "SHA256"))
            self.assertEqual(digest, hashlib.sha256(files[name]).hexdigest())
        # The asahi-installer manifest's second field is the name (the engine reads entry.split()[1]).
        self.assertEqual({line.split()[1] for line in extras["manifest.txt"].decode().splitlines()}, set(files))
        self.assertEqual(extras["source.txt"], b"26C0000x\n")
        digest, name = extras["firmware.tar.sha256"].decode().split()
        self.assertEqual((digest, name), (hashlib.sha256(extras["firmware.tar"]).hexdigest(), "firmware.tar"))
        with tarfile.open(fileobj=io.BytesIO(extras["firmware.tar"])) as archive:
            self.assertEqual({m.name for m in archive.getmembers() if m.isfile()}, set(files))
            for member in archive.getmembers():
                self.assertEqual((member.uid, member.gid, member.mtime), (0, 0, 0))
                self.assertFalse(member.name.startswith(("/", ".")) or ".." in member.name)

    def test_the_outputs_are_reproducible(self):
        first = x.build_outputs(self.host())
        second = x.build_outputs(self.host())
        self.assertEqual(first[:2], second[:2])

    def test_a_run_writes_private_files_and_a_dry_run_nothing(self):
        out = self.base / "out"
        args = argparse.Namespace(out=str(out), dry_run=True, expect_build=None, skip_als=False)
        with contextlib.redirect_stdout(io.StringIO()):
            x.run(args, self.host())
        self.assertFalse(out.exists())
        args.dry_run = False
        with contextlib.redirect_stdout(io.StringIO()):
            x.run(args, self.host())
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o700")
        written = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
        self.assertEqual(written, ["apple/aop-als-cal.bin", "apple/centauri/j716s-ftab.bin", "firmware.tar",
                                   "firmware.tar.sha256", "manifest.txt", "source.txt"])
        for path in out.rglob("*"):
            if path.is_file():
                self.assertEqual(path.stat().st_mode & 0o077, 0, path)

    def test_an_output_directory_with_anything_in_it_is_never_touched(self):
        out = self.base / "out"
        out.mkdir()
        (out / "keep").write_bytes(b"mine")
        args = argparse.Namespace(out=str(out), dry_run=False, expect_build=None, skip_als=False)
        with self.assertRaisesRegex(x.Refusal, "not empty"), contextlib.redirect_stdout(io.StringIO()):
            x.run(args, self.host())
        self.assertEqual((out / "keep").read_bytes(), b"mine")
        self.assertEqual([p.name for p in out.iterdir()], ["keep"])
        link = self.base / "link"
        link.symlink_to(out)
        with self.assertRaisesRegex(x.Refusal, "not a directory"):
            x.write_outputs(str(link), {}, {})

    def test_no_out_and_no_dry_run_is_refused_after_the_checks(self):
        args = argparse.Namespace(out=None, dry_run=False, expect_build=None, skip_als=False)
        with self.assertRaisesRegex(x.Refusal, "give --out"), contextlib.redirect_stdout(io.StringIO()):
            x.run(args, self.host())

    def test_the_printout_shows_only_names_sizes_and_short_hashes(self):
        marker = b"MARKER-CAL-VALUE-0123456789abcdef"
        host = self.host(als=x.synthetic_als((marker,)))
        stream = io.StringIO()
        args = argparse.Namespace(out=str(self.base / "o"), dry_run=False, expect_build=None, skip_als=False)
        with contextlib.redirect_stdout(stream):
            x.run(args, host)
        text = stream.getvalue()
        self.assertNotIn(marker.decode(), text)
        for digest in re.findall(r"[0-9a-f]{17,}", text):
            self.fail("a long hex string in the printout: " + digest)
        # The calibration bytes are in the calibration file and nowhere else we write.
        written = (self.base / "o/apple/aop-als-cal.bin").read_bytes()
        self.assertEqual(written, marker)
        for name in ("manifest.txt", "source.txt", "firmware.tar.sha256"):
            self.assertNotIn(marker, (self.base / "o" / name).read_bytes())


class Refusals(Base):
    def refused(self, pattern, host=None, **options):
        with self.assertRaisesRegex(x.Refusal, pattern):
            x.build_outputs(host or self.host(), **options)

    def test_wrong_mac_os_and_chip(self):
        self.refused("not a Mac17,8", self.host(model="Mac15,9"))
        self.refused("runs on macOS", self.host(system="linux"))
        self.refused("Apple silicon", self.host(machine="x86_64"))
        self.refused("older than 27.3", self.host(version="27.2"))
        self.refused("older than 27.3", self.host(version="26.6.2"))
        x.build_outputs(self.host(version="27.4"))
        x.build_outputs(self.host(version="28.0"))

    def test_the_version_pairing(self):
        self.refused("version mismatch", self.host(build="26D1234a"))
        self.refused("not the expected", self.host(), expect_build="26C5035r")
        x.build_outputs(self.host(), expect_build="26C0000x")
        two = self.base / "two"
        one, other = x.synthetic_bundle(str(two / "a")), x.synthetic_bundle(str(two / "b"))
        host = self.host(one)
        host.bundle_candidates = lambda: [one, other]
        self.refused("2 restore bundles match", host)

    def test_a_manifest_that_is_not_this_boards_static_production_one(self):
        for label, changes, pattern in (
                ("chip", dict(chip=0x2025), "CHIP/BORD"), ("board", dict(board=0x840), "CHIP/BORD"),
                ("prod", dict(production=False), "production"),
                ("ecid", dict(extra=[(b"ECID", x._der_integer(0x1122334455))]), "ECID"),
                ("bnch", dict(extra=[(b"BNCH", x.tlv(0x04, b"\0" * 20))]), "BNCH"),
                ("snon", dict(extra=[(b"snon", x.tlv(0x04, b"\0" * 20))]), "snon"),
                ("nonc", dict(extra=[(b"Nonc", x.tlv(0x04, b"\0" * 20))]), "Nonc")):
            with self.subTest(label):
                self.refused(pattern, self.host(self.bundle(label, **changes)))

    def test_a_bundle_that_is_not_what_the_manifest_covers(self):
        original = x.synthetic_ftab(x.SYNTHETIC_ENTRIES)
        parsed = x.ftab_parse(original)
        signed = (pathlib.Path(self.bundle("g")) / x.MANIFEST_PATH).read_bytes()
        tampered = bytearray(original)
        tampered[parsed["entries"][0][1]] ^= 1
        self.refused("digest of image", self.host(self.bundle("t", ftab=bytes(tampered), manifest=signed)))
        ticketed = bytearray(original)
        struct.pack_into("<II", ticketed, 0x10, 0x30, 4)
        self.refused("already carries a ticket", self.host(self.bundle("k", ftab=bytes(ticketed))))
        self.refused("after its last entry", self.host(self.bundle("p", ftab=original + b"\0\0\0\0", manifest=signed)))
        self.refused("rkosftab", self.host(self.bundle("m", ftab=b"x" * 64, manifest=signed)))
        self.refused("IM4M", self.host(self.bundle("i", manifest=b"\x30\x03\x01\x01\x00")))
        self.refused("unknown variant", self.host(self.bundle(
            "h", ftab=original[:8] + b"\1\0\0\0" + original[12:], manifest=signed)))

    def test_inputs_that_are_not_regular_files(self):
        bundle = self.bundle("l")
        target = pathlib.Path(bundle) / x.FTAB_PATH
        data = target.read_bytes()
        target.unlink()
        (self.base / "elsewhere").write_bytes(data)
        target.symlink_to(self.base / "elsewhere")
        self.refused("not a regular file", self.host(bundle))
        target.unlink()
        self.refused("not a regular file", self.host(bundle))

    def test_the_ambient_light_calibration(self):
        self.refused("no `als` node", self.host(als=None))
        self.refused("different CalibrationData", self.host(als=x.synthetic_als((b"AB", b"CD"))))
        self.refused("empty", self.host(als=x.synthetic_als((b"",))))
        self.refused("no CalibrationData", self.host(als=plistlib.dumps([{"IORegistryEntryName": "als"}])))
        self.refused("property list", self.host(als=b"not a plist"))
        self.refused("larger than any", self.host(als=x.synthetic_als((b"x" * (1 << 17),))))
        files, _, notes = x.build_outputs(self.host(als=None), skip_als=True)
        self.assertEqual(list(files), [x.FTAB_NAME])
        self.assertTrue(any("skipped" in note for note in notes))

    def test_the_cli_refuses_this_machine_and_writes_nothing(self):
        # Any Mac that is not a J716s (the Studio, a laptop): the real Host reads only the model first.
        model = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.model"], capture_output=True, text=True).stdout.strip() \
            if sys.platform == "darwin" else ""
        if model == x.MODEL:
            self.skipTest("this is a J716s: the refusal does not apply")
        out = self.base / "out"
        for options in (["--dry-run"], ["--out", str(out)]):
            done = subprocess.run([sys.executable, "-I", str(SCRIPT), *options], capture_output=True, text=True)
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn("REFUSED:", done.stderr)
            self.assertIn("nothing was written", done.stderr)
        self.assertFalse(out.exists())


class PrivacyAndPortability(Base):
    def test_the_script_never_reads_an_identifier(self):
        import ast
        tree = ast.parse(SCRIPT.read_text())
        docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                      and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
        strings = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                   and isinstance(node.value, str) and id(node) not in docstrings]
        for forbidden in ("system_profiler", "ioplatformserialnumber", "ioplatformuuid", "uniquechipid", "diskutil",
                          "nvram", "bputil", "csrutil", "kmutil", "sudo", "http"):
            self.assertEqual([text for text in strings if forbidden in text.lower()], [], forbidden)
        for module in ("urllib", "socket", "http", "ssl", "ftplib"):
            self.assertNotIn(module, {alias.name.split(".")[0] for node in ast.walk(tree)
                                      if isinstance(node, ast.Import) for alias in node.names})
        commands = {text for text in strings if text.startswith("/usr/")}
        self.assertEqual(commands, {"/usr/sbin/sysctl", "/usr/bin/sw_vers", "/usr/sbin/ioreg"})
        self.assertIn("als", strings)
        self.assertNotIn("-l", [t for t in strings if t.startswith("-") and len(t) == 2 and t != "-l"], "ioreg is read only")

    def test_only_the_standard_library_and_python_3_8_syntax(self):
        import ast
        tree = ast.parse(SCRIPT.read_text(), feature_version=(3, 8))
        modules = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        modules |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(modules, {"argparse", "hashlib", "io", "os", "plistlib", "re", "struct", "subprocess", "sys",
                                       "tarfile", "tempfile"})
        for node in ast.walk(tree):
            self.assertNotIsInstance(node, getattr(ast, "Match", ()))
        self.assertNotIn("removeprefix", SCRIPT.read_text())


@unittest.skipUnless(engine("omarchy_n1"), "no omarchy-mac-installer checkout (OMARCHY_MAC_INSTALLER)")
class AgainstTheEngine(Base):
    def test_the_stitched_ftab_is_the_engines_byte_for_byte(self):
        n1 = engine("omarchy_n1")
        bundle = pathlib.Path(self.bundle())
        ftab, manifest = (bundle / x.FTAB_PATH).read_bytes(), (bundle / x.MANIFEST_PATH).read_bytes()
        self.assertEqual(x.stitch(ftab, manifest), n1.stitch(ftab, manifest))
        self.assertEqual((x.FTAB_NAME, x.FTAB_PATH, x.MANIFEST_PATH, x.WANT_CHIP, x.WANT_BOARD),
                         (n1.FIRMWARE_NAME, n1.FTAB_PATH, n1.MANIFEST_PATH, n1.WANT_CHIP, n1.WANT_BOARD))

    def test_both_refuse_the_same_manifests(self):
        n1 = engine("omarchy_n1")
        for changes in (dict(chip=1), dict(board=1), dict(production=False), dict(extra=[(b"ECID", x._der_integer(7))]),
                        dict(extra=[(b"snon", x.tlv(0x04, b"\0" * 8))])):
            bundle = pathlib.Path(self.bundle("c%d" % len(os.listdir(self.base)), **changes))
            ftab, manifest = (bundle / x.FTAB_PATH).read_bytes(), (bundle / x.MANIFEST_PATH).read_bytes()
            with self.assertRaises(n1.N1Error) as engine_error:
                n1.stitch(ftab, manifest)
            with self.assertRaises(x.Refusal) as our_error:
                x.stitch(ftab, manifest)
            self.assertEqual(str(our_error.exception), str(engine_error.exception))

    def test_the_calibration_is_the_engines(self):
        als = engine("omarchy_als")
        for copies in ((b"\x05\x04abc",), (b"AB", b"AB")):
            data = x.synthetic_als(copies)
            self.assertEqual(x.als_from_ioreg(data), als.raw_calibration_from_ioreg(data))
        for data in (x.synthetic_als((b"AB", b"CD")), x.synthetic_als((b"",)), b"junk"):
            with self.assertRaises(x.Refusal):
                x.als_from_ioreg(data)
            with self.assertRaises(als.AlsError):
                als.raw_calibration_from_ioreg(data)
        self.assertEqual((x.ALS_NAME, x.MAX_ALS_BYTES), (als.RAW_FIRMWARE_NAME, als.MAXIMUM_RAW_CALIBRATION))


@unittest.skipUnless(MK_FTAB.is_file(), "mk-ftab-w3.py is not in this checkout")
class AgainstTheHandTool(Base):
    def test_the_stitched_ftab_is_mk_ftab_w3_s_byte_for_byte(self):
        tool = load("mk_ftab_w3", MK_FTAB)
        bundle = pathlib.Path(self.bundle())
        private = self.base / "private"
        private.mkdir()
        tool.FW, tool.IM4M = bundle / x.FTAB_PATH, bundle / x.MANIFEST_PATH
        tool.PRIV, tool.OUT = private.resolve(), private.resolve() / "j716s-ftab-w3.bin"
        with contextlib.redirect_stdout(io.StringIO()):
            tool.main()
        expected = tool.OUT.read_bytes()
        self.assertEqual(x.stitch(tool.FW.read_bytes(), tool.IM4M.read_bytes()), expected)
        self.assertEqual((x.WANT_CHIP, x.WANT_BOARD, x.MAX_DRIVER_BYTES), (tool.WANT_CHIP, tool.WANT_BORD, tool.MAX_DRIVER))


if __name__ == "__main__":
    unittest.main()
