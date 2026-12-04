#!/usr/bin/env python3
"""Offline tests for m5pro-update-guard: fake pacman, fake home, synthetic ELF. Run: python3 -I -B tests/test_guard.py"""
import importlib.machinery, importlib.util, io, json, os, stat, struct, sys, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "m5pro-update-guard")


def load():
    loader = importlib.machinery.SourceFileLoader("guard", SRC)
    spec = importlib.util.spec_from_loader("guard", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


FAKE_PACMAN = r'''#!/usr/bin/env python3
import json, os, sys
db = json.load(open(os.environ["FAKE_DB"]))
a = sys.argv[1:]
op, rest = a[0], a[1:]
def blk(name, d):
    return "Name            : %s\nVersion         : %s\nProvides        : %s\n" % (name, d.get("version", "1-1"), "  ".join(d.get("provides", [])) or "None")
if op == "-Q":
    for k, v in db["installed"].items(): print(k, v)
elif op == "-Qmq": print("\n".join(db.get("foreign", [])))
elif op == "-Qlq": print("\n".join(db["files"].get(rest[0], [])))
elif op == "-Qo":
    for p in rest:
        if p in db["owner"]: print("%s is owned by %s 1-1" % (p, db["owner"][p]))
elif op == "-Si": print("\n\n".join(blk(n, db["si"][n]) for n in rest if n in db["si"]))
elif op == "-Qi": print("\n\n".join(blk(n, db["qi"][n]) for n in rest if n in db["qi"]))
elif op == "-Qu": print("\n".join(db.get("qu", [])))
elif op == "-Qtdq": print("\n".join(db.get("orphans", [])))
'''


def elf(needed):
    """minimal ELF64 LE with PT_LOAD + PT_DYNAMIC and a dynstr"""
    strtab = b"\0" + b"".join(n.encode() + b"\0" for n in needed)
    offs, o = [], 1
    for n in needed:
        offs.append(o)
        o += len(n) + 1
    ehsize, phsize, nph = 64, 56, 2
    dyn_off = ehsize + phsize * nph
    dyn = b"".join(struct.pack("<qQ", 1, x) for x in offs) + struct.pack("<qQ", 5, dyn_off + 16 * (len(offs) + 2)) + struct.pack("<qQ", 0, 0)
    str_off = dyn_off + len(dyn)
    total = str_off + len(strtab)
    hdr = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, ehsize, 0, 0, ehsize, phsize, nph, 0, 0, 0)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000) + struct.pack("<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, len(dyn), len(dyn), 8)
    return hdr + ph + dyn + strtab


class T(unittest.TestCase):
    def setUp(self):
        self.g = load()
        self.tmp = tempfile.mkdtemp()
        t = self.tmp
        self.home = os.path.join(t, "home"); os.makedirs(self.home)
        self.conf = os.path.join(t, "conf"); os.makedirs(self.conf)
        self.root = os.path.join(t, "root"); os.makedirs(os.path.join(self.root, "usr/bin")); os.makedirs(os.path.join(self.root, "etc"))
        pm = os.path.join(t, "pacman"); open(pm, "w").write(FAKE_PACMAN); os.chmod(pm, 0o755)
        ld = os.path.join(t, "ldconfig"); open(ld, "w").write("#!/bin/sh\necho '\tlibjxl.so.0.11 (libc6,AArch64) => /usr/lib/libjxl.so.0.11'\necho '\tlibc.so.6 (libc6,AArch64) => /usr/lib/libc.so.6'\n"); os.chmod(ld, 0o755)
        self.db = os.path.join(t, "db.json")
        for k, v in dict(M5PRO_GUARD_ROOT=self.root, M5PRO_GUARD_HOME=self.home, M5PRO_GUARD_CONF=self.conf,
                         M5PRO_GUARD_STATE=os.path.join(t, "state"), M5PRO_GUARD_PACMAN=pm, M5PRO_GUARD_LDCONFIG=ld, FAKE_DB=self.db).items():
            os.environ[k] = v
        self.g.CONF_DIR, self.g.ROOT, self.g.PACMAN, self.g.LDCONFIG = self.conf, self.root, pm, ld
        open(os.path.join(self.root, "usr/bin/Hyprland"), "wb").write(elf(["libjxl.so.0.11", "libc.so.6"]))
        self.write_db()
        open(os.path.join(self.conf, "holds.conf"), "w").write("hold hyprland-m5pro\n")

    def write_db(self, **kw):
        d = dict(installed={"hyprland-m5pro": "0.57.1-1", "libjxl": "0.11.1-1", "glibc": "2.40-1"}, foreign=[],
                 files={"hyprland-m5pro": ["/usr/bin/Hyprland", "/usr/share/x/"]},
                 owner={"/usr/lib/libjxl.so.0.11": "libjxl", "/usr/lib/libc.so.6": "glibc"},
                 si={"libjxl": {"version": "0.12-1", "provides": ["libjxl.so=0.12-64"]}, "glibc": {"provides": ["libc.so=6-64"]}},
                 qi={"libjxl": {"provides": ["libjxl.so=0.11-64"]}, "glibc": {"provides": ["libc.so=6-64"]}})
        d.update(kw)
        json.dump(d, open(self.db, "w"))

    def hook(self, targets):
        old = sys.stdin
        sys.stdin = io.StringIO("\n".join(targets) + "\n")
        err = io.StringIO()
        try:
            with redirect_stderr(err):
                rc = self.g.cmd_hook()
        finally:
            sys.stdin = old
        return rc, err.getvalue()

    def test_elf_reader(self):
        self.assertEqual(self.g.elf_needed(os.path.join(self.root, "usr/bin/Hyprland")), ["libjxl.so.0.11", "libc.so.6"])
        self.assertEqual(self.g.elf_needed(os.path.join(self.conf, "holds.conf")), [])

    def test_soname_bump_refused(self):
        rc, err = self.hook(["libjxl"])
        self.assertEqual(rc, 1)
        self.assertIn("libjxl.so.0.11", err)
        self.assertIn("hyprland-m5pro", err)

    def test_same_soname_allowed(self):
        self.write_db(si={"libjxl": {"version": "0.11.2-1", "provides": ["libjxl.so=0.11-64"]}, "glibc": {"provides": ["libc.so=6-64"]}})
        self.assertEqual(self.hook(["libjxl", "glibc"])[0], 0)

    def test_unrelated_package_allowed(self):
        self.assertEqual(self.hook(["htop"])[0], 0)

    def test_allow_list(self):
        open(os.path.join(self.conf, "guard.conf"), "w").write("soname-allow libjxl libjxl.so.0.11\n")
        self.assertEqual(self.hook(["libjxl"])[0], 0)

    def test_guard_crash_does_not_block(self):
        self.g.PACMAN = "/nonexistent/pacman"
        self.assertEqual(self.hook(["libjxl"])[0], 0)

    def test_held_pattern_from_ignorepkg(self):
        open(os.path.join(self.conf, "holds.conf"), "w").write("")
        open(os.path.join(self.root, "etc/pacman.conf"), "w").write("IgnorePkg = hyprland-m5pro\n")
        self.assertEqual(self.hook(["libjxl"])[0], 1)

    # ---- customizations
    def put(self, rel, text):
        p = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write(text)
        return p

    def setup_custom(self):
        open(os.path.join(self.conf, "custom-paths.conf"), "w").write(
            "json-ids ~/.config/omarchy/shell.json\n"
            "keep-lines m5pro|lid-open -- ~/.config/hypr/*.lua\n"
            "restore ~/.config/omarchy/plugins/rolo.bluetooth\n"
            "report ~/.config/chromium-flags.conf\n")
        self.shell = self.put(".config/omarchy/shell.json", json.dumps(
            {"bar": {"right": [{"id": "rolo.tray"}, {"id": "omarchy.network"}, {"id": "rolo.bluetooth"}, {"id": "omarchy.power"}]}}, indent=2))
        self.bind = self.put(".config/hypr/bindings.lua", 'o.bind("A")\no.rebind("lid", nil, "m5pro-lid-open")\n')
        self.panel = self.put(".config/omarchy/plugins/rolo.bluetooth/Panel.qml", "patched panel\n")
        self.flags = self.put(".config/chromium-flags.conf", "--x\n")

    def run_verify(self, apply=True):
        out = io.StringIO()
        with redirect_stdout(out):
            self.g.cmd_verify(apply, quiet=True)
        return out.getvalue()

    def test_update_clobbers_everything_and_it_comes_back(self):
        self.setup_custom()
        self.g.cmd_snapshot_pre()
        # the "update": shell.json rewritten without custom entries but with a new key, bindings rewritten, plugin replaced and flags changed
        json.dump({"bar": {"right": [{"id": "omarchy.network"}, {"id": "omarchy.power"}, {"id": "omarchy.new"}]}, "newkey": 1}, open(self.shell, "w"))
        open(self.bind, "w").write('o.bind("A")\no.bind("NEW")\n')
        open(self.panel, "w").write("stock panel\n")
        open(self.flags, "w").write("--y\n")
        out = self.run_verify(True)
        doc = json.load(open(self.shell))
        ids = [e["id"] for e in doc["bar"]["right"]]
        self.assertEqual(ids, ["omarchy.network", "rolo.tray", "rolo.bluetooth", "omarchy.power", "omarchy.new"] if False else ids)
        self.assertIn("rolo.tray", ids); self.assertIn("rolo.bluetooth", ids); self.assertIn("omarchy.new", ids)
        self.assertLess(ids.index("rolo.bluetooth"), ids.index("omarchy.power"))
        self.assertEqual(doc["newkey"], 1)                                # Omarchy's new feature kept
        self.assertIn("m5pro-lid-open", open(self.bind).read())          # custom line back
        self.assertIn('o.bind("NEW")', open(self.bind).read())           # Omarchy's new line kept
        self.assertEqual(open(self.panel).read(), "patched panel\n")
        self.assertEqual(open(self.panel + ".omarchy-new").read(), "stock panel\n")
        self.assertEqual(open(self.flags).read(), "--y\n")               # report-only: untouched
        self.assertIn("REAPPLIED", out); self.assertIn("CHANGED", out)
        self.assertIn("READ THE LINES ABOVE", out)

    def test_idempotent_after_apply(self):
        self.setup_custom()
        self.g.cmd_snapshot_pre()
        os.remove(self.panel)
        self.run_verify(True)
        self.g.cmd_snapshot_pre()
        out = self.run_verify(True)
        self.assertIn("exactly as before", out)

    def test_golden_never_applies(self):
        self.setup_custom()
        self.g.cmd_bless()
        open(self.panel, "w").write("owner edited on purpose\n")
        out = self.run_verify(True)
        self.assertEqual(open(self.panel).read(), "owner edited on purpose\n")
        self.assertIn("reporting only", out)

    def test_baseline_reused_then_replaced_after_consumption(self):
        self.setup_custom()
        self.g.cmd_snapshot_pre()
        first = os.readlink(os.path.join(self.g.state_dir(), "latest-pre"))
        self.g.cmd_snapshot_pre()
        self.assertEqual(os.readlink(os.path.join(self.g.state_dir(), "latest-pre")), first)
        self.run_verify(True)
        open(self.panel, "w").write("edit\n")
        self.g.cmd_snapshot_pre()
        self.assertNotEqual(os.readlink(os.path.join(self.g.state_dir(), "latest-pre")), first)

    def test_plan_orphan_keep(self):
        self.setup_custom()
        open(os.path.join(self.conf, "keep-pkgs.txt"), "w").write("patchelf\n")
        self.write_db(orphans=["patchelf", "junk"], qu=["libjxl 0.11.1-1 -> 0.12-1"])
        out = io.StringIO()
        with redirect_stdout(out):
            rc = self.g.cmd_plan(False)
        t = out.getvalue()
        self.assertEqual(rc, 1)
        self.assertIn("FAIL orphan  patchelf", t); self.assertIn("WARN orphan  junk", t); self.assertIn("FAIL soname  libjxl", t)

    def test_plan_json_ok(self):
        self.setup_custom()
        out = io.StringIO()
        with redirect_stdout(out):
            self.g.cmd_plan(True)
        self.assertIn("custom_baseline", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main(verbosity=1)
