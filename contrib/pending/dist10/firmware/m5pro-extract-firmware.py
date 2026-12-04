#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""m5pro-extract-firmware: run on YOUR OWN 16-inch MacBook Pro (M5 Pro, Mac17,8, J716s), booted into macOS.

It builds the two per-machine firmware files Linux needs from what macOS already keeps on this Mac,
and lays them out the way the ESP's vendorfw/ directory wants them. Python 3.8+ standard library only.

  1. The N1 (Wi-Fi/Bluetooth) FTAB: the restore bundle's Firmware/t2026macG1/Release/ftab.bin with the
     board's static Image4 manifest (centauri/centauri.j716sap.im4m) stitched in as its ticket. The
     manifest has no ECID and no nonce, so the file is per board and per macOS build, not per unit.
     Logic ported from omarchy-mac-installer Engine/overlay/src/omarchy_n1.py, itself a port of
     m5pro-linux contrib/pending/wireless/aurora-n1/w3/mk-ftab-w3.py.
  2. The ambient light sensor calibration: the CalibrationData of the `als` node of `ioreg`
     (apple/aop-als-cal.bin), as Engine/overlay/src/omarchy_als.py reads it.

Output (a NEW or EMPTY directory, private: mode 0700, files 0600):
  apple/centauri/j716s-ftab.bin   the stitched FTAB
  apple/aop-als-cal.bin           the calibration
  manifest.txt                    FILE <name> SHA256 <sha256> lines, as asahi-installer writes them
  firmware.tar                    those two files, lib/firmware-relative, reproducible
  firmware.tar.sha256             `sha256sum -c` form, as m5pro-vendorfw checks it
  source.txt                      the restore bundle's macOS build (what vendorfw/source.txt holds)

Copy the contents to the Linux ESP's vendorfw/ (the same place the installer would put them). Not produced:
firmware.cpio, which the installer engine writes for its Recovery baseline; m5pro-vendorfw reads the tar. Apple
firmware is NEVER published: do not attach these files to an issue, a PR or a chat.

What it refuses (exit 2, nothing written): not macOS on Apple silicon; a Mac that is not Mac17,8;
macOS older than 27.3; no restore bundle, or one built for another macOS than the one running; an
FTAB or manifest that is not this board's (chip 0x2026, board 0x841, production), that carries an ECID
or a nonce, or whose image digests do not match the FTAB; an ambient light calibration that is absent,
empty or ambiguous (--skip-als to go without); an output directory that is not empty.

It never prints or stores a serial number, UDID, ECID or an ambient light value. The only derived data
it shows is the first 16 hex digits of the SHA-256 of each output file.

  python3 m5pro-extract-firmware.py --dry-run            read and check everything, write nothing
  python3 m5pro-extract-firmware.py --out ~/j716s-fw     do it
  python3 m5pro-extract-firmware.py --self-test          synthetic data only; runs on any Mac
"""
import argparse
import hashlib
import io
import os
import plistlib
import re
import struct
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_VERSION = 1

# --- what this script is for -------------------------------------------------------------------
MODEL = "Mac17,8"
MIN_MACOS = (27, 3)
FTAB_NAME = "apple/centauri/j716s-ftab.bin"
ALS_NAME = "apple/aop-als-cal.bin"
FTAB_PATH = "Firmware/t2026macG1/Release/ftab.bin"
MANIFEST_PATH = "centauri/centauri.j716sap.im4m"
WANT_CHIP = 0x2026
WANT_BOARD = 0x841
MAX_DRIVER_BYTES = 64 << 20
MAX_INPUT_BYTES = 64 << 20
MAX_ALS_BYTES = 1 << 16
PREBOOT = "/System/Volumes/Preboot"


class Refusal(Exception):
    """A check that must stop the run before anything is written."""


# --- FTAB and Image4 manifest (omarchy_n1.py) -------------------------------------------------
def ftab_parse(data, what="ftab"):
    if len(data) < 0x30 or data[0x20:0x28] != b"rkosftab":
        raise Refusal("%s: no rkosftab magic at 0x20" % what)
    header = struct.unpack_from("<8I", data, 0)
    count, unknown = struct.unpack_from("<2I", data, 0x28)
    table_end = 0x30 + 16 * count
    if not 0 < count < 1024 or table_end > len(data):
        raise Refusal("%s: entry count %d does not fit" % (what, count))
    entries, ranges = [], []
    for index in range(count):
        tag, offset, size, extra = struct.unpack_from("<4sIII", data, 0x30 + 16 * index)
        if offset < table_end or offset + size > len(data):
            raise Refusal("%s: entry %d %r out of bounds" % (what, index, tag))
        entries.append((tag, offset, size, extra))
        ranges.append((offset, offset + size))
    ranges.sort()
    for (_, first_end), (second_start, _) in zip(ranges, ranges[1:]):
        if second_start < first_end:
            raise Refusal("%s: overlapping entries" % what)
    tags = [entry[0] for entry in entries]
    if len(set(tags)) != len(tags):
        raise Refusal("%s: duplicate tags" % what)
    return {
        "header": header, "count": count, "unknown": unknown, "entries": entries,
        "table_end": table_end, "data_end": max(end for _, end in ranges),
        "ticket_offset": header[4], "ticket_length": header[5],
    }


def _der(data, at):
    """(tag byte, tag number, value start, value length) of the DER element at AT."""
    try:
        tag = data[at]
        cursor = at + 1
        number = tag & 0x1F
        if number == 0x1F:
            number = 0
            while True:
                byte = data[cursor]
                cursor += 1
                number = (number << 7) | (byte & 0x7F)
                if not byte & 0x80:
                    break
        length = data[cursor]
        cursor += 1
        if length & 0x80:
            count = length & 0x7F
            if not 0 < count <= 4:
                raise Refusal("bad DER length")
            length = int.from_bytes(data[cursor:cursor + count], "big")
            cursor += count
    except IndexError:
        raise Refusal("truncated DER element")
    if cursor + length > len(data):
        raise Refusal("DER element runs past its container")
    return tag, number, cursor, length


def _children(data, start, length):
    cursor, end = start, start + length
    while cursor < end:
        tag, number, value, size = _der(data, cursor)
        yield tag, number, value, size
        cursor = value + size
    if cursor != end:
        raise Refusal("DER children overrun")


def _fourcc(number):
    return number.to_bytes(4, "big") if number.bit_length() <= 32 else b"????"


def _properties(data, start, length):
    found = {}
    for tag, number, value, size in _children(data, start, length):
        if tag & 0xE0 != 0xE0:
            raise Refusal("unexpected element in a property set")
        wrapped = list(_children(data, value, size))
        if len(wrapped) != 1:
            raise Refusal("malformed property")
        _, _, inner_start, inner_length = wrapped[0]
        parts = list(_children(data, inner_start, inner_length))
        if len(parts) < 2:
            raise Refusal("malformed property")
        name = data[parts[0][2]:parts[0][2] + parts[0][3]]
        if name != _fourcc(number):
            raise Refusal("property name mismatch")
        kind, _, value_start, value_length = parts[1]
        found[name] = (kind, data[value_start:value_start + value_length])
    return found


def manifest_parse(data):
    """(manifest properties, {image tag: properties}) of an IM4M."""
    tag, _, start, length = _der(data, 0)
    if tag != 0x30 or start + length != len(data):
        raise Refusal("IM4M: not one DER SEQUENCE spanning the file")
    top = list(_children(data, start, length))
    if len(top) < 4 or top[0][0] != 0x16 or data[top[0][2]:top[0][2] + top[0][3]] != b"IM4M":
        raise Refusal("IM4M: no 'IM4M' header")
    if top[2][0] != 0x31:
        raise Refusal("IM4M: no manifest body SET")
    if top[3][0] != 0x04:
        raise Refusal("IM4M: no signature OCTET STRING")
    body = None
    for _, number, value, size in _children(data, top[2][2], top[2][3]):
        if _fourcc(number) == b"MANB":
            body = (value, size)
    if body is None:
        raise Refusal("IM4M: no MANB")
    wrapped = list(_children(data, *body))
    if len(wrapped) != 1:
        raise Refusal("IM4M: malformed MANB")
    sequence = list(_children(data, wrapped[0][2], wrapped[0][3]))
    if (len(sequence) < 2 or data[sequence[0][2]:sequence[0][2] + sequence[0][3]] != b"MANB"
            or sequence[1][0] != 0x31):
        raise Refusal("IM4M: malformed MANB")
    manifest, images = None, {}
    for _, number, value, size in _children(data, sequence[1][2], sequence[1][3]):
        entry = list(_children(data, value, size))
        if len(entry) != 1:
            raise Refusal("IM4M: malformed MANB entry")
        inner = list(_children(data, entry[0][2], entry[0][3]))
        if len(inner) < 2 or inner[1][0] != 0x31:
            raise Refusal("IM4M: malformed MANB entry")
        name = data[inner[0][2]:inner[0][2] + inner[0][3]]
        if name != _fourcc(number):
            raise Refusal("IM4M: malformed MANB entry")
        properties = _properties(data, inner[1][2], inner[1][3])
        if name == b"MANP":
            manifest = properties
        else:
            images[name] = properties
    if manifest is None:
        raise Refusal("IM4M: no MANP")
    return manifest, images


def _integer(properties, key):
    kind, value = properties[key]
    if kind != 0x02:
        raise Refusal("IM4M: MANP %s is not an INTEGER" % key.decode())
    return int.from_bytes(value, "big")


def _boolean(properties, key):
    kind, value = properties[key]
    if kind != 0x01 or len(value) != 1:
        raise Refusal("IM4M: MANP %s is not a BOOLEAN" % key.decode())
    return value[0] != 0


def check_manifest(manifest_bytes, ftab_bytes, ftab):
    """The manifest is this board's static production one and covers this FTAB."""
    manifest, images = manifest_parse(manifest_bytes)
    for key in (b"ECID", b"BNCH", b"snon", b"Nonc"):
        if key in manifest:
            raise Refusal("IM4M: MANP has %s: a per-unit ticket, not the static manifest" % key.decode())
    for key in (b"CHIP", b"BORD", b"CPRO", b"CSEC"):
        if key not in manifest:
            raise Refusal("IM4M: MANP has no %s" % key.decode())
    if _integer(manifest, b"CHIP") != WANT_CHIP or _integer(manifest, b"BORD") != WANT_BOARD:
        raise Refusal("IM4M: CHIP/BORD are not the J716s N1's (0x2026/0x841)")
    if not (_boolean(manifest, b"CPRO") and _boolean(manifest, b"CSEC")):
        raise Refusal("IM4M: not the production manifest (CPRO and CSEC must be true)")
    entries = {entry[0]: entry for entry in ftab["entries"]}
    for tag, properties in sorted(images.items()):
        if b"DGST" not in properties:
            raise Refusal("IM4M: image %s has no DGST" % tag.decode("latin1"))
        if tag not in entries:
            raise Refusal("IM4M: image %s has no FTAB entry" % tag.decode("latin1"))
        _, offset, size, _ = entries[tag]
        digest = properties[b"DGST"][1]
        if len(digest) != 48 or hashlib.sha384(ftab_bytes[offset:offset + size]).digest() != digest:
            raise Refusal("IM4M: digest of image %s does not match its FTAB entry" % tag.decode("latin1"))
    if not images:
        raise Refusal("IM4M: the manifest covers no image")
    return sorted(images)


def stitch(ftab_bytes, manifest_bytes):
    """The FTAB with MANIFEST_BYTES as its ticket, after every check the driver and ftabutil make."""
    ftab = ftab_parse(ftab_bytes, "input ftab")
    if ftab["ticket_offset"] or ftab["ticket_length"]:
        raise Refusal("input ftab already carries a ticket (0x10/0x14 not zero)")
    if any(ftab["header"][index] for index in (2, 3, 4, 5, 6, 7)) or ftab["unknown"]:
        raise Refusal("input ftab header words 0x08-0x1f / 0x2c are not all zero: unknown variant")
    if ftab["data_end"] != len(ftab_bytes):
        raise Refusal("input ftab has 0x%x bytes after its last entry" % (len(ftab_bytes) - ftab["data_end"]))
    if len(ftab_bytes) % 4:
        raise Refusal("input ftab length is not 4-aligned")
    check_manifest(manifest_bytes, ftab_bytes, ftab)

    ticket_offset = len(ftab_bytes)
    header = bytearray(ftab_bytes[:0x30])
    struct.pack_into("<II", header, 0x10, ticket_offset, len(manifest_bytes))
    result = bytes(header) + ftab_bytes[0x30:] + manifest_bytes

    again = ftab_parse(result, "output ftab")
    if (again["count"], again["entries"]) != (ftab["count"], ftab["entries"]):
        raise Refusal("output entry table differs from the input's")
    if (result[0x30:ticket_offset] != ftab_bytes[0x30:] or result[:0x10] != ftab_bytes[:0x10]
            or result[0x18:0x30] != ftab_bytes[0x18:0x30]):
        raise Refusal("output changed bytes other than the ticket fields")
    if ((again["ticket_offset"], again["ticket_length"]) != (ticket_offset, len(manifest_bytes))
            or ticket_offset + len(manifest_bytes) != len(result)):
        raise Refusal("ticket fields wrong")
    if ticket_offset < again["table_end"] or ticket_offset < again["data_end"]:
        raise Refusal("ticket overlaps the table or an entry")
    if result[ticket_offset:] != manifest_bytes:
        raise Refusal("ticket bytes differ from the manifest")
    if not 0x30 <= len(result) <= MAX_DRIVER_BYTES or result[0x20:0x28] != b"rkosftab":
        raise Refusal("output fails the driver's size/magic check")
    tag, _, start, length = _der(result, ticket_offset)
    if tag != 0x30 or start + length != len(result):
        raise Refusal("ticket is not one DER element ending at EOF")
    return result


# --- ambient light calibration (omarchy_als.py) ------------------------------------------------
def _calibration_values(node, found):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "CalibrationData" and isinstance(value, (bytes, bytearray)):
                found.append(bytes(value))
            else:
                _calibration_values(value, found)
    elif isinstance(node, list):
        for item in node:
            _calibration_values(item, found)


def als_from_ioreg(data):
    """The one CalibrationData an `ioreg -r -a -n als -l` plist carries (equal copies count once)."""
    try:
        tree = plistlib.loads(data)
    except Exception:
        raise Refusal("the `als` IORegistry output is not a property list")
    found = []
    _calibration_values(tree, found)
    if not found:
        raise Refusal("the `als` node has no CalibrationData")
    if any(value != found[0] for value in found):
        raise Refusal("the `als` subtree has %d different CalibrationData values; not guessing" % len(set(found)))
    if not found[0]:
        raise Refusal("the `als` CalibrationData is empty")
    if len(found[0]) > MAX_ALS_BYTES:
        raise Refusal("the `als` CalibrationData is larger than any calibration record")
    return found[0]


# --- this Mac -------------------------------------------------------------------------------------
def _run(command):
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        raise Refusal("cannot run %s: %s" % (command[0], error.strerror or error))
    if done.returncode != 0:
        raise Refusal("%s failed (exit %d)" % (command[0], done.returncode))
    return done.stdout


class Host:
    """What the script asks of the machine it runs on. The self-test and test_extract.py substitute it."""

    def __init__(self, restore_bundle=None, ioreg_als=None):
        self._bundle, self._ioreg = restore_bundle, ioreg_als

    def platform(self):
        return sys.platform, os.uname().machine

    def model(self):
        return _run(["/usr/sbin/sysctl", "-n", "hw.model"]).decode().strip()

    def macos_version(self):
        return _run(["/usr/bin/sw_vers", "-productVersion"]).decode().strip()

    def macos_build(self):
        return _run(["/usr/bin/sw_vers", "-buildVersion"]).decode().strip()

    def bundle_candidates(self):
        """Restore bundles of the running macOS: an explicit one, else Preboot's <volume group>/restore."""
        if self._bundle:
            return [self._bundle]
        try:
            names = sorted(os.listdir(PREBOOT))
        except OSError as error:
            raise Refusal("cannot read %s: %s" % (PREBOOT, error.strerror or error))
        return [os.path.join(PREBOOT, name, "restore") for name in names
                if os.path.isfile(os.path.join(PREBOOT, name, "restore", "BuildManifest.plist"))]

    def als_plist(self):
        if self._ioreg:
            return read_file(self._ioreg, "the saved ioreg output")
        out = _run(["/usr/sbin/ioreg", "-r", "-a", "-n", "als", "-l"])
        if not out.strip():
            raise Refusal("no `als` node: this Mac has no ambient light sensor")
        return out


def read_file(path, what):
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            raise Refusal("%s is not a regular file" % what)
        if os.path.getsize(path) > MAX_INPUT_BYTES:
            raise Refusal("%s is larger than %d bytes" % (what, MAX_INPUT_BYTES))
        with open(path, "rb") as stream:
            return stream.read()
    except OSError as error:
        raise Refusal("cannot read %s: %s" % (what, error.strerror or error))


def version_tuple(text):
    found = re.match(r"^(\d+)\.(\d+)", text.strip())
    if not found:
        raise Refusal("cannot read the macOS version")
    return int(found.group(1)), int(found.group(2))


def bundle_build(bundle):
    try:
        with open(os.path.join(bundle, "BuildManifest.plist"), "rb") as stream:
            value = plistlib.load(stream).get("ProductBuildVersion")
    except Exception:
        raise Refusal("the restore bundle's BuildManifest.plist is unreadable")
    if not isinstance(value, str) or not re.match(r"^[0-9A-Za-z]{4,12}$", value):
        raise Refusal("the restore bundle names no build")
    return value


# --- the run --------------------------------------------------------------------------------------
def preflight(host, expect_build=None):
    """Refuse a Mac or a macOS this firmware is not for. Returns (macOS version, macOS build)."""
    system, machine = host.platform()
    if system != "darwin" or machine != "arm64":
        raise Refusal("this runs on macOS on Apple silicon, your own %s (this is %s/%s)" % (MODEL, system, machine))
    model = host.model()
    if model != MODEL:
        raise Refusal("this Mac is a %s, not a %s (16-inch MacBook Pro, M5 Pro): its firmware is not this board's"
                      % (model or "unknown model", MODEL))
    version, build = host.macos_version(), host.macos_build()
    if version_tuple(version) < MIN_MACOS:
        raise Refusal("macOS %s is older than %d.%d: update to macOS 27.3 first (the stub needs it, and so does the "
                      "firmware bundle)" % (version, MIN_MACOS[0], MIN_MACOS[1]))
    if expect_build and build != expect_build:
        raise Refusal("macOS build %s is not the expected %s" % (build, expect_build))
    return version, build


def choose_bundle(host, running_build):
    candidates = []
    for path in host.bundle_candidates():
        candidates.append((path, bundle_build(path)))
    if not candidates:
        raise Refusal("no restore bundle (Preboot/<volume group>/restore) for this macOS")
    same = [(path, build) for path, build in candidates if build == running_build]
    if not same:
        raise Refusal("version mismatch: the restore bundle is build %s but macOS %s is running; the N1 manifest "
                      "and the image digests belong to one build. Reboot after the update finished, or run this "
                      "from the macOS the bundle belongs to" % (candidates[0][1], running_build))
    if len(same) != 1:
        raise Refusal("%d restore bundles match this macOS build; not guessing between them" % len(same))
    return same[0]


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def reproducible_tar(files):
    """firmware.tar: the files, sorted, owned by root, mtime 0, so the same inputs give the same bytes."""
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.GNU_FORMAT) as archive:
        made = set()
        for name in sorted(files):
            parts = name.split("/")
            for depth in range(1, len(parts)):
                directory = "/".join(parts[:depth])
                if directory not in made:
                    info = tarfile.TarInfo(directory)
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, 0
                    archive.addfile(info)
                    made.add(directory)
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(files[name]), 0o644, 0
            archive.addfile(info, io.BytesIO(files[name]))
    return stream.getvalue()


def build_outputs(host, expect_build=None, skip_als=False):
    """Read, check and build everything; returns (files by name, extras by name, notes). Writes nothing."""
    version, build = preflight(host, expect_build)
    bundle, bundle_id = choose_bundle(host, build)
    ftab_data = read_file(os.path.join(bundle, *FTAB_PATH.split("/")), FTAB_PATH)
    manifest_data = read_file(os.path.join(bundle, *MANIFEST_PATH.split("/")), MANIFEST_PATH)
    stitched = stitch(ftab_data, manifest_data)
    files = {FTAB_NAME: stitched}
    notes = ["macOS %s (%s); restore bundle build %s" % (version, build, bundle_id)]
    if skip_als:
        notes.append("ambient light calibration skipped (--skip-als): the light sensor will not report on Linux")
    else:
        files[ALS_NAME] = als_from_ioreg(host.als_plist())
    tar = reproducible_tar(files)
    manifest = "".join("FILE %s SHA256 %s\n" % (name, sha256(files[name])) for name in sorted(files))
    extras = {
        "manifest.txt": manifest.encode(),
        "firmware.tar": tar,
        "firmware.tar.sha256": ("%s  firmware.tar\n" % sha256(tar)).encode(),
        "source.txt": (bundle_id + "\n").encode(),
    }
    return files, extras, notes


def describe(files, extras):
    lines = []
    for name in sorted(files):
        lines.append("  %-32s %9d bytes  sha256 %s..." % (name, len(files[name]), sha256(files[name])[:16]))
    for name in sorted(extras):
        lines.append("  %-32s %9d bytes" % (name, len(extras[name])))
    return lines


def write_outputs(out, files, extras):
    """Create OUT (new or empty), write every file mode 0600, never replace or delete anything."""
    if os.path.lexists(out):
        if os.path.islink(out) or not os.path.isdir(out):
            raise Refusal("%s exists and is not a directory" % out)
        if os.listdir(out):
            raise Refusal("%s is not empty: pick a new directory (nothing is overwritten)" % out)
    else:
        os.makedirs(out, mode=0o700)
    os.chmod(out, 0o700)
    everything = dict(files)
    everything.update(extras)
    for name in sorted(everything):
        path = os.path.join(out, *name.split("/"))
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(everything[name])
    for name in sorted(everything):
        with open(os.path.join(out, *name.split("/")), "rb") as stream:
            if stream.read() != everything[name]:
                raise Refusal("%s reads back different: stopping" % name)


def run(args, host):
    files, extras, notes = build_outputs(host, args.expect_build, args.skip_als)
    for note in notes:
        print(note)
    print(("would write" if args.dry_run else "wrote") + " (%s):" % (args.out or "no --out given"))
    for line in describe(files, extras):
        print(line)
    if args.dry_run:
        print("dry run: nothing was written")
        return 0
    if not args.out:
        raise Refusal("give --out DIR (a new or empty directory), or --dry-run")
    write_outputs(os.path.abspath(os.path.expanduser(args.out)), files, extras)
    print("done. Copy the contents to the ESP's vendorfw/ directory. Never publish these files.")
    return 0


# --- the self-test: synthetic data only -------------------------------------------------------
def _length(size):
    if size < 0x80:
        return bytes([size])
    raw = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def tlv(tag, content):
    return bytes([tag]) + _length(len(content)) + content


def private(name, content):
    number = int.from_bytes(name, "big")
    groups = []
    while True:
        groups.append(number & 0x7F)
        number >>= 7
        if not number:
            break
    groups.reverse()
    encoded = bytes(value | (0x80 if index < len(groups) - 1 else 0) for index, value in enumerate(groups))
    return b"\xff" + encoded + _length(len(content)) + content


def _ia5(text):
    return tlv(0x16, text)


def _der_integer(value):
    return tlv(0x02, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big"))


def _der_boolean(value):
    return tlv(0x01, b"\xff" if value else b"\0")


def _prop(name, value):
    return private(name, tlv(0x30, _ia5(name) + value))


def synthetic_im4m(images, chip=WANT_CHIP, board=WANT_BOARD, production=True, extra=()):
    manp = _prop(b"CHIP", _der_integer(chip)) + _prop(b"BORD", _der_integer(board))
    manp += _prop(b"CPRO", _der_boolean(production)) + _prop(b"CSEC", _der_boolean(production))
    for name, value in extra:
        manp += _prop(name, value)
    entries = private(b"MANP", tlv(0x30, _ia5(b"MANP") + tlv(0x31, manp)))
    for tag, digest in images.items():
        entries += private(tag, tlv(0x30, _ia5(tag) + tlv(0x31, _prop(b"DGST", tlv(0x04, digest)))))
    manb = private(b"MANB", tlv(0x30, _ia5(b"MANB") + tlv(0x31, entries)))
    return tlv(0x30, _ia5(b"IM4M") + _der_integer(0) + tlv(0x31, manb) + tlv(0x04, b"\x01" * 64))


def synthetic_ftab(entries):
    """The restore bundle's layout: a table, the entries, and no ticket."""
    offset = 0x30 + 16 * len(entries)
    table, blob = b"", b""
    for tag, data in entries:
        table += struct.pack("<4sIII", tag, offset + len(blob), len(data), 0)
        blob += data
    return bytes(0x20) + b"rkosftab" + struct.pack("<II", len(entries), 0) + table + blob


SYNTHETIC_ENTRIES = [(b"rkos", (b"synthetic kernel image " * 7).ljust(164, b".")),
                     (b"bt  ", (b"synthetic bluetooth image " * 5).ljust(132, b".")),
                     (b"conf", (b"synthetic configuration " * 3).ljust(76, b"."))]


def synthetic_bundle(directory, build="26C0000x", ftab=None, manifest=None, **manifest_changes):
    """A restore-bundle directory of made-up bytes with the layout of the real one."""
    entries = SYNTHETIC_ENTRIES
    ftab = ftab if ftab is not None else synthetic_ftab(entries)
    if manifest is None:
        parsed = ftab_parse(ftab)
        covered = {entry[0]: hashlib.sha384(ftab[entry[1]:entry[1] + entry[2]]).digest()
                   for entry in parsed["entries"] if entry[0] != b"conf"}
        manifest = synthetic_im4m(covered, **manifest_changes)
    for relative, data in ((FTAB_PATH, ftab), (MANIFEST_PATH, manifest)):
        path = os.path.join(directory, *relative.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as stream:
            stream.write(data)
    with open(os.path.join(directory, "BuildManifest.plist"), "wb") as stream:
        plistlib.dump({"ProductBuildVersion": build}, stream)
    return directory


def synthetic_als(copies=(b"\x05\x04synthetic-als",), name="als"):
    leaf = [{"IORegistryEntryName": "leaf%d" % index, "CalibrationData": data} for index, data in enumerate(copies)]
    return plistlib.dumps([{"IORegistryEntryName": name, "IORegistryEntryChildren": [
        {"IORegistryEntryName": "child", "IORegistryEntryChildren": leaf}]}])


class FakeHost(Host):
    def __init__(self, bundle, als=None, system="darwin", machine="arm64", model=MODEL, version="27.3", build="26C0000x"):
        Host.__init__(self, restore_bundle=bundle)
        self.fake = dict(system=system, machine=machine, model=model, version=version, build=build, als=als)

    def platform(self):
        return self.fake["system"], self.fake["machine"]

    def model(self):
        return self.fake["model"]

    def macos_version(self):
        return self.fake["version"]

    def macos_build(self):
        return self.fake["build"]

    def als_plist(self):
        if self.fake["als"] is None:
            raise Refusal("no `als` node: this Mac has no ambient light sensor")
        return self.fake["als"]


def self_test():
    """Everything above against synthetic bytes and a fake Mac: nothing real is read, nothing leaves the temp dir."""
    checks = []

    def check(label, condition):
        if not condition:
            raise AssertionError(label)
        checks.append(label)

    def refuses(label, host, pattern, **options):
        try:
            build_outputs(host, **options)
        except Refusal as error:
            check(label + " (" + str(error)[:60] + ")", re.search(pattern, str(error)) is not None)
        else:
            raise AssertionError(label + ": not refused")

    with tempfile.TemporaryDirectory(prefix="m5pro-extract-selftest-") as base:
        good = synthetic_bundle(os.path.join(base, "good"))
        host = FakeHost(good, als=synthetic_als())
        files, extras, _ = build_outputs(host)
        check("a synthetic bundle builds the FTAB and the calibration", set(files) == {FTAB_NAME, ALS_NAME})
        stitched = files[FTAB_NAME]
        again = ftab_parse(stitched)
        check("the FTAB carries the manifest as its ticket", again["ticket_length"] > 0
              and again["ticket_offset"] + again["ticket_length"] == len(stitched))
        check("the manifest lists both files with their sha256",
              extras["manifest.txt"].decode() == "".join(
                  "FILE %s SHA256 %s\n" % (name, sha256(files[name])) for name in sorted(files)))
        with tarfile.open(fileobj=io.BytesIO(extras["firmware.tar"])) as archive:
            names = sorted(member.name for member in archive.getmembers() if member.isfile())
            check("the tar holds exactly the two files", names == sorted(files))
            check("the tar files are the outputs", archive.extractfile(FTAB_NAME).read() == stitched)
        check("the tar is reproducible", build_outputs(host)[1]["firmware.tar"] == extras["firmware.tar"])
        check("the tar's checksum line is sha256sum's form",
              extras["firmware.tar.sha256"].decode() == "%s  firmware.tar\n" % sha256(extras["firmware.tar"]))
        check("a calibration given twice is one record", als_from_ioreg(synthetic_als((b"AB", b"AB"))) == b"AB")

        # An end-to-end run writes private files into a new directory, and a dry run writes nothing.
        out = os.path.join(base, "out")
        args = argparse.Namespace(out=out, dry_run=True, expect_build=None, skip_als=False)
        stdout, sys.stdout = sys.stdout, io.StringIO()
        try:
            run(args, host)
            check("--dry-run creates nothing", not os.path.exists(out))
            args.dry_run = False
            run(args, host)
            printed = sys.stdout.getvalue()
        finally:
            sys.stdout = stdout
        check("the run writes the vendorfw layout",
              sorted(os.listdir(out)) == ["apple", "firmware.tar", "firmware.tar.sha256", "manifest.txt", "source.txt"])
        check("outputs are private", all(os.stat(os.path.join(out, name)).st_mode & 0o077 == 0
                                          for name in ("firmware.tar", "manifest.txt", FTAB_NAME)))
        check("the printout shows names, sizes and 16 hex digits only",
              "sha256 " + sha256(stitched)[:16] in printed and sha256(stitched)[:17] not in printed
              and sha256(files[ALS_NAME]) not in printed)
        try:
            write_outputs(out, files, extras)
        except Refusal as error:
            check("a directory with files in it is refused", "not empty" in str(error))
        else:
            raise AssertionError("an existing output was overwritten")

        # Refusals: each stops before anything is written.
        refuses("a Mac that is not Mac17,8", FakeHost(good, synthetic_als(), model="Mac16,7"), r"not a Mac17,8")
        refuses("not macOS", FakeHost(good, synthetic_als(), system="linux"), r"runs on macOS")
        refuses("an Intel Mac", FakeHost(good, synthetic_als(), machine="x86_64"), r"Apple silicon")
        refuses("macOS 27.2", FakeHost(good, synthetic_als(), version="27.2"), r"older than 27\.3")
        refuses("a macOS build that is not the expected one", host, r"not the expected", expect_build="26C9999z")
        refuses("a bundle of another build", FakeHost(good, synthetic_als(), build="26D0001a"), r"version mismatch")
        refuses("no bundle", FakeHost(os.path.join(base, "none"), synthetic_als()), r"BuildManifest|restore")
        for label, changes, pattern in (
                ("another chip", dict(chip=0x2025), r"CHIP/BORD"),
                ("another board", dict(board=0x842), r"CHIP/BORD"),
                ("a non-production manifest", dict(production=False), r"production"),
                ("a per-unit ECID", dict(extra=[(b"ECID", _der_integer(1))]), r"ECID"),
                ("a nonce", dict(extra=[(b"snon", tlv(0x04, b"\0" * 20))]), r"snon")):
            refuses(label, FakeHost(synthetic_bundle(os.path.join(base, label), **changes), synthetic_als()), pattern)
        original = synthetic_ftab(SYNTHETIC_ENTRIES)
        with open(os.path.join(good, *MANIFEST_PATH.split("/")), "rb") as stream:
            signed = stream.read()
        tampered = bytearray(original)
        tampered[ftab_parse(original)["entries"][0][1]] ^= 1
        bundle = synthetic_bundle(os.path.join(base, "digest"), ftab=bytes(tampered), manifest=signed)
        refuses("an FTAB whose digests the manifest does not cover", FakeHost(bundle, synthetic_als()), r"digest of image")
        ticketed = bytearray(synthetic_ftab(SYNTHETIC_ENTRIES))
        struct.pack_into("<II", ticketed, 0x10, 0x30, 4)
        refuses("an FTAB that already has a ticket", FakeHost(
            synthetic_bundle(os.path.join(base, "ticket"), ftab=bytes(ticketed)), synthetic_als()), r"already carries a ticket")
        refuses("no ambient light node", FakeHost(good, None), r"no `als` node")
        refuses("different calibration copies", FakeHost(good, synthetic_als((b"AB", b"CD"))), r"different CalibrationData")
        refuses("an empty calibration", FakeHost(good, synthetic_als((b"",))), r"empty")
        refuses("no calibration at all", FakeHost(good, plistlib.dumps([{"IORegistryEntryName": "als"}])), r"no CalibrationData")
        files_no_als, _, notes = build_outputs(FakeHost(good, None), skip_als=True)
        check("--skip-als goes without the calibration, and says so",
              set(files_no_als) == {FTAB_NAME} and any("skipped" in note for note in notes))
        check("the self-test left no output behind", not os.path.exists(os.path.join(base, "none")))
    return len(checks), checks


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build the J716s's N1 FTAB and ambient light calibration from this Mac's own macOS "
                    "(run on a MacBook Pro 16-inch, M5 Pro, Mac17,8). Never prints or stores serials, ECID or sensor values.")
    parser.add_argument("--out", metavar="DIR", help="a new or empty directory to write the vendorfw layout into")
    parser.add_argument("--dry-run", action="store_true", help="read and check everything, write nothing")
    parser.add_argument("--self-test", action="store_true", help="run against synthetic data only (any Mac), then exit")
    parser.add_argument("--skip-als", action="store_true", help="do not require the ambient light calibration")
    parser.add_argument("--expect-build", metavar="BUILD", help="refuse unless macOS is exactly this build (e.g. 26C5035r)")
    parser.add_argument("--restore-bundle", metavar="DIR", help="read this restore bundle instead of Preboot's (it must still "
                        "belong to the running macOS build)")
    parser.add_argument("--ioreg-als", metavar="FILE", help="read a saved `ioreg -r -a -n als -l` instead of running it")
    args = parser.parse_args(argv)
    try:
        if args.self_test:
            count, _ = self_test()
            print("self-test: %d checks passed (synthetic data only; nothing real was read or written)" % count)
            return 0
        return run(args, Host(args.restore_bundle, args.ioreg_als))
    except Refusal as error:
        print("REFUSED: %s" % error, file=sys.stderr)
        print("nothing was written.", file=sys.stderr)
        return 2
    except AssertionError as error:
        print("self-test FAILED: %s" % error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
