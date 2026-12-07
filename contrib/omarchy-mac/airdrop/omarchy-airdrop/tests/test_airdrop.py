# SPDX-License-Identifier: MIT
"""Unit tests for omarchy-airdrop: archive formats, plist bodies, HTTP helpers, mDNS packets, debugfs parsing.

  python3 -m unittest discover -s tests        (from the item folder; TMPDIR decides where scratch files go)
Runs on any OS with Python 3.11+ (no root, no AWDL; the receiver tests need the openssl command, as the daemon does).
"""
import gzip
import hashlib
import io
import json
import os
import plistlib
import re
import select
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files", "usr", "local", "lib", "omarchy-airdrop"))

from omarchy_airdrop import agent, archive, awdl, config, contacts, daemon, mdns, proto, receiver, sender  # noqa: E402

FX = os.path.join(HERE, "fixtures")
LIB = os.path.join(HERE, "..", "files", "usr", "local", "lib", "omarchy-airdrop")
REAL_EXTRACT_AS = receiver.extract_as           # the harness below mocks it; the upload-end tests use the real one



def rd(path):
    with open(path, "rb") as f:
        return f.read()


def wr(path, data):
    with open(path, "wb") as f:
        f.write(data)


def fx(name):
    with open(os.path.join(FX, name), "rb") as f:
        return f.read()


STUDIO_TXT = rd(os.path.join(FX, "studio-to-mbp-test.txt"))


def split(data, n):
    return [data[i:i + n] for i in range(0, len(data), n)] or [b""]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_macos_dvzip_captures(self):
        """Both real macOS 27 uploads decode (multi-record) to an odc cpio holding the 70-byte test file."""
        for name in ("macos27-upload-1.x-dvzip", "macos27-upload-2.x-dvzip"):
            body = fx(name)
            for step in (1, 7, 4096):                       # any chunking of the body
                dest = os.path.join(self.dir, f"{name}-{step}")
                os.makedirs(dest)
                ex = archive.extract_stream(split(body, step), "application/x-dvzip", dest)
                self.assertEqual(ex.files, ["studio-to-mbp-test.txt"])
                got = rd(os.path.join(dest, "studio-to-mbp-test.txt"))
                self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(STUDIO_TXT).hexdigest())

    def test_complete_archive_without_end_of_body(self):
        """The upload counts once the cpio trailer is in, even if the end of the body never arrives (airdrop-14)."""
        body = fx("macos27-upload-2.x-dvzip")
        dest = os.path.join(self.dir, "cut")
        os.makedirs(dest)
        ex = archive.extract_stream([body[:-4]], "application/x-dvzip", dest)
        self.assertTrue(ex.done)
        self.assertEqual(rd(os.path.join(dest, "studio-to-mbp-test.txt")), STUDIO_TXT)

    def test_archive_complete_at_the_end_of_the_trailer_record(self):
        """extract_stream stops pulling chunks once the cpio trailer and the rest of its dvzip record are in, and not
        before: nothing after it (macOS 27's terminator, which often never comes) is waited for (airdrop-18)."""
        body = fx("macos27-upload-1.x-dvzip")
        pulled = []

        def chunks(parts):
            for p in parts:
                pulled.append(p)
                yield p
            self.fail("read past the end of the archive")      # the stream would block here (no terminator)
        cut = len(body) - 3                                     # inside the last record (the trailer's)
        dest = os.path.join(self.dir, "a")
        os.makedirs(dest)
        ex = archive.extract_stream(chunks([body[:cut], body[cut:]]), "application/x-dvzip", dest)
        self.assertTrue(ex.done)
        self.assertEqual(len(pulled), 2, "returned before the trailer's record was complete")
        # a stored final record: the trailer is readable long before its record ends
        payload = archive.DvzipDecoder().feed(body)
        t = payload.rindex(b"070707")                           # the trailer entry: the last record
        stored = body[:-41] + struct.pack(">I", archive.STORED | (len(payload) - t)) + payload[t:]
        self.assertEqual(archive.DvzipDecoder().feed(stored), payload)
        for cut in (len(stored) - 100, len(stored) - 1):
            pulled.clear()
            dest = os.path.join(self.dir, f"s{cut}")
            os.makedirs(dest)
            ex = archive.extract_stream(chunks([stored[:cut], stored[cut:]]), "application/x-dvzip", dest)
            self.assertEqual(len(pulled), 2)
            self.assertEqual(rd(os.path.join(dest, "studio-to-mbp-test.txt")), STUDIO_TXT)

    def test_dvzip_records(self):
        d = archive.DvzipDecoder()
        out = d.feed(fx("macos27-upload-2.x-dvzip"))
        d.close()
        self.assertGreater(d.records, 1)
        self.assertTrue(out.startswith(b"070707"))
        self.assertEqual(len(out) % 512, 0)

    def test_dvzip_stored_records(self):
        """Records with the top bit set carry their bytes as they are (macOS does this for incompressible pieces)."""
        payload = os.urandom(70000) + b"x" * 5000
        body = (struct.pack(">I", archive.STORED | 65536) + payload[:65536] +
                struct.pack(">I", len(z := zlib.compress(payload[65536:]))) + z +
                struct.pack(">I", 0))
        for n in (1, 7, 4096, len(body)):
            d = archive.DvzipDecoder()
            out = b"".join(d.feed(p) for p in split(body, n)) + d.close()
            self.assertEqual(out, payload)
            self.assertTrue(d.done)
        for bad in (struct.pack(">I", archive.STORED), struct.pack(">I", archive.STORED | (32 << 20))):
            with self.assertRaises(archive.FormatError):
                archive.DvzipDecoder().feed(bad + b"x")

    def test_dvzip_truncated(self):
        body = fx("macos27-upload-1.x-dvzip")
        d = archive.DvzipDecoder()
        d.feed(body[:-5])
        with self.assertRaises(archive.FormatError):
            d.close()

    def _tree(self):
        src = os.path.join(self.dir, "src")
        os.makedirs(os.path.join(src, "Folder", "sub"))
        wr(os.path.join(src, "a.txt"), b"hello\n")
        big = os.urandom(3 << 20) + b"tail"
        wr(os.path.join(src, "big.bin"), big)
        wr(os.path.join(src, "Folder", "sub", "x.sh"), b"#!/bin/sh\n")
        os.chmod(os.path.join(src, "Folder", "sub", "x.sh"), 0o755)
        wr(os.path.join(src, "Folder", "empty"), b"")
        return src, big

    def _roundtrip(self, fmt, record=1 << 20):
        src, big = self._tree()
        paths = [os.path.join(src, n) for n in ("a.txt", "big.bin", "Folder")]
        sc = archive.scan(paths)
        self.assertEqual([i["name"] for i in sc["items"]], ["a.txt", "big.bin", "Folder"])
        self.assertTrue(sc["items"][2]["dir"])
        self.assertEqual(sc["bytes"], 6 + len(big) + 10)
        raw = b"".join(archive.cpio_stream(sc["members"]))
        self.assertEqual(len(raw), sc["cpio_bytes"])
        enc, ctype = archive.encoder_for(fmt, record)
        body = b"".join(enc.feed(c) for c in split(raw, 65536)) + enc.close()
        dl = os.path.join(self.dir, "Downloads")
        os.makedirs(dl)
        wr(os.path.join(dl, "a.txt"), b"older")      # name collision
        saved, n = archive.extract_to_downloads(split(body, 10007), ctype, dl, "t1")
        self.assertEqual([os.path.basename(p) for p in saved], ["a (1).txt", "big.bin", "Folder"])
        self.assertEqual(rd(os.path.join(dl, "big.bin")), big)
        self.assertEqual(rd(os.path.join(dl, "a (1).txt")), b"hello\n")
        self.assertEqual(rd(os.path.join(dl, "a.txt")), b"older")
        x = os.path.join(dl, "Folder", "sub", "x.sh")
        self.assertTrue(os.access(x, os.X_OK))
        self.assertTrue(os.path.isfile(os.path.join(dl, "Folder", "empty")))
        self.assertFalse(any(n.startswith(".omarchy-airdrop") for n in os.listdir(dl)))
        self.assertEqual(n, sc["bytes"])
        return body

    def test_record_layout_like_macos(self):
        """One dvzip record per cpio entry, starting with ".", as the Studio's own upload."""
        def entries(body):
            d, out, i = archive.DvzipDecoder(), [], 0
            while i < len(body):
                n = struct.unpack(">I", body[i:i + 4])[0]
                rec = zlib.decompress(body[i + 4:i + 4 + n])
                namesize = int(rec[59:65], 8)
                out.append(rec[76:76 + namesize - 1].decode())
                i += 4 + n
            return out
        self.assertEqual(entries(fx("macos27-upload-2.x-dvzip")), [".", "./studio-to-mbp-test.txt", "TRAILER!!!"])
        src = os.path.join(self.dir, "s")
        os.makedirs(src)
        wr(os.path.join(src, "f.txt"), b"x" * 100)
        sc = archive.scan([os.path.join(src, "f.txt")])
        enc = archive.DvzipEncoder()
        body = b"".join(enc.frame(c) for c in archive.cpio_stream(sc["members"])) + enc.close()
        self.assertEqual(entries(body), [".", "./f.txt", "TRAILER!!!"])

    def test_roundtrip_dvzip_multi_record(self):
        body = self._roundtrip("dvzip", record=1 << 20)
        d = archive.DvzipDecoder()
        d.feed(body)
        self.assertGreaterEqual(d.records, 4)

    def test_deflate_skips_what_does_not_shrink(self):
        """Random data (a photo, a video) is wrapped at level 0 instead of being run through level 6; text is
        compressed; either way a record is a zlib stream that inflates to its data."""
        rnd, text = os.urandom(65536), b"the quick brown fox jumps over the lazy dog\n" * 1500
        stored = archive.deflate(rnd)
        self.assertEqual(zlib.decompress(stored), rnd)
        self.assertLess(len(stored), len(rnd) + 64)
        packed = archive.deflate(text)
        self.assertEqual(zlib.decompress(packed), text)
        self.assertLess(len(packed), len(text) // 10)
        with mock.patch.object(archive.zlib, "compress", wraps=zlib.compress) as comp:
            archive.deflate(rnd)
            self.assertEqual([c.args[1] for c in comp.call_args_list], [1, 0])      # the sample, then the wrap
            comp.reset_mock()
            archive.deflate(text)
            self.assertEqual([c.args[1] for c in comp.call_args_list], [1, 6])
            comp.reset_mock()
            archive.deflate(rnd[:1000])                                               # small: no sample
            self.assertEqual([c.args[1] for c in comp.call_args_list], [6])
        # a record that is half text and half random: its middle decides, and the result is right either way
        for mixed in (text[:30000] + rnd[:35536], rnd[:35536] + text[:30000]):
            self.assertEqual(zlib.decompress(archive.deflate(mixed)), mixed)

    def test_encoder_records_decode_like_macos_records(self):
        """Random and text pieces as the encoder frames them, through the receiver's own decoder."""
        pieces = [os.urandom(65536), b"abc " * 16384, os.urandom(70), b"", os.urandom(65536)]
        enc = archive.DvzipEncoder()
        body = b"".join(enc.frame(p) for p in pieces) + enc.close()
        d = archive.DvzipDecoder()
        self.assertEqual(d.feed(body) + d.close(), b"".join(pieces))
        self.assertEqual(d.records, 4)

    def test_encoder_records_in_parallel_equal_the_serial_ones(self):
        """Compressing several records at once changes nothing on the wire: same records, same order, whatever the
        workers' speed; ending the loop early (a cancel, a decline) ends the threads."""
        pieces = [os.urandom(65536) if i % 3 == 0 else (b"text %d " % i) * 9000 for i in range(40)] + [b"", b"end"]
        serial = [(len(p), archive.DvzipEncoder().frame(p)) for p in pieces]
        for workers in (1, 2, 4, 8):
            self.assertEqual(list(archive.DvzipEncoder().records(iter(pieces), workers)), serial, workers)
        gz = archive.GzipEncoder()
        body = b"".join(rec for _n, rec in gz.records(iter(pieces))) + gz.close()
        self.assertEqual(zlib.decompress(body, 47), b"".join(pieces))
        def workers():
            return [t for t in threading.enumerate() if t.name.startswith("dvzip")]
        it = archive.DvzipEncoder().records(iter(pieces * 5), 4)
        next(it)
        self.assertTrue(workers())
        it.close()
        self.assertEqual(workers(), [])

    def test_roundtrip_gzip_cpio(self):
        body = self._roundtrip("cpio")
        self.assertEqual(body[:2], b"\x1f\x8b")

    def test_gzip_python_and_newc(self):
        """gzip from another encoder, and a newc archive (as libarchive/OpenDrop write)."""
        def newc(name, data, mode=0o100644):
            nb = name.encode() + b"\0"
            h = b"070701" + b"".join(b"%08X" % v for v in (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(nb), 0))
            h += nb
            h += b"\0" * ((-len(h)) % 4)
            return h + data + b"\0" * ((-len(data)) % 4)
        arc = newc("./n.txt", b"newc data") + newc("TRAILER!!!", b"", 0)
        dest = os.path.join(self.dir, "newc")
        os.makedirs(dest)
        archive.extract_stream([gzip.compress(arc)], "application/x-cpio", dest)
        self.assertEqual(rd(os.path.join(dest, "n.txt")), b"newc data")

    def test_hostile_names(self):
        def odc(name, data, mode=0o100644):
            nb = name.encode() + b"\0"
            return ("070707%06o%06o%06o%06o%06o%06o%06o%011o%06o%011o" % (0, 1, mode, 0, 0, 1, 0, 0, len(nb), len(data))).encode() + nb + data
        arc = (odc("../evil.txt", b"x") + odc("/etc/passwd2", b"y") + odc("ok/../../up", b"z")
               + odc("link", b"/etc/passwd", 0o120777) + odc("good.txt", b"g") + odc("TRAILER!!!", b"", 0))
        dest = os.path.join(self.dir, "hostile")
        os.makedirs(dest)
        ex = archive.extract_stream([arc], "application/x-cpio-raw", dest)
        self.assertEqual(sorted(os.listdir(dest)), ["etc", "good.txt"])   # "/etc/passwd2" lands inside dest
        self.assertFalse(os.path.exists(os.path.join(self.dir, "evil.txt")))
        self.assertIn("link", ex.skipped)
        self.assertIn("../evil.txt", ex.skipped)

    def test_appledouble_skipped(self):
        """iOS sends "._IMG.JPG" (AppleDouble metadata) next to a photo: only the photo is saved."""
        def odc(name, data, mode=0o100644):
            nb = name.encode() + b"\0"
            return ("070707%06o%06o%06o%06o%06o%06o%06o%011o%06o%011o" % (0, 1, mode, 0, 0, 1, 0, 0, len(nb), len(data))).encode() + nb + data
        arc = (odc("./IMG_0090.JPG", b"jpeg") + odc("./._IMG_0090.JPG", b"\x00\x05\x16\x07meta")
               + odc("dir/__MACOSX/x", b"m") + odc("TRAILER!!!", b"", 0))
        dest = os.path.join(self.dir, "appledouble")
        os.makedirs(dest)
        ex = archive.extract_stream([arc], "application/x-cpio-raw", dest)
        self.assertEqual(os.listdir(dest), ["IMG_0090.JPG"])
        self.assertEqual(ex.files, ["IMG_0090.JPG"])
        self.assertIn("./._IMG_0090.JPG", ex.skipped)

    def test_no_trailer(self):
        raw = b"".join(archive.cpio_stream([]))[:-40]
        with self.assertRaises(archive.FormatError):
            archive.extract_stream([raw[:30]], "application/x-cpio-raw", self.dir)

    def test_tool_scan_pack_extract(self):
        """The subprocess entry points the daemon uses (scan -> pack -> extract)."""
        import subprocess
        lib = os.path.join(HERE, "..", "files", "usr", "local", "lib", "omarchy-airdrop")
        code = f"import sys; sys.path.insert(0, {lib!r}); from omarchy_airdrop.archive import _main; sys.exit(_main(sys.argv[1:]))"
        src, big = self._tree()
        sc = subprocess.run([sys.executable, "-I", "-c", code, "scan", os.path.join(src, "big.bin")],
                            capture_output=True, check=True).stdout
        framed = subprocess.run([sys.executable, "-I", "-c", code, "pack"], input=sc, capture_output=True,
                                check=True).stdout
        pieces, i = [], 0
        while i < len(framed):
            n = struct.unpack(">I", framed[i:i + 4])[0]
            pieces.append(framed[i + 4:i + 4 + n])
            i += 4 + n
        self.assertEqual(len(pieces), 1 + 49 + 1)      # ".", big.bin in 49 pieces of <= 64 KB, trailer
        self.assertLessEqual(max(map(len, pieces)), archive.RECORD)
        dl = os.path.join(self.dir, "dl2")
        enc = archive.DvzipEncoder()
        body = b"".join(enc.frame(p) for p in pieces) + enc.close()
        res = subprocess.run([sys.executable, "-I", "-c", code, "extract", dl, "application/x-dvzip", "y"],
                             input=body, capture_output=True, check=True).stdout
        out = json.loads(res)
        self.assertEqual([os.path.basename(p) for p in out["saved"]], ["big.bin"])
        self.assertEqual(rd(out["saved"][0]), big)


class ProtoTests(unittest.TestCase):
    def test_parse_macos_ask(self):
        a = proto.parse_ask(fx("macos27-ask-request.plist"), "fe80::3851:cff:fe8f:c098")
        self.assertEqual(a.transfer_id, "E607E079-C3F5-49A9-8564-E4A8AF22BA4E")
        self.assertEqual(a.sender, "Rolando’s Mac Studio M2")
        self.assertEqual(a.sender_model, "Mac Studio")
        self.assertEqual(a.files, [{"name": "studio-to-mbp-test.txt", "type": "public.plain-text", "size": 70,
                                    "dir": False}])
        self.assertEqual(a.bytes, 70)
        self.assertFalse(a.is_url)
        self.assertEqual(json.loads(json.dumps(a.to_json()))["sender"], a.sender)

    def test_our_ask_matches_macos_shape(self):
        """Our /Ask has every key macOS 27's own /Ask has, except the Apple ID ones (Everyone mode)."""
        mac = plistlib.loads(fx("macos27-ask-request.plist"))
        items = [{"name": "a.txt", "type": "public.plain-text", "size": 5, "dir": False}]
        ours = plistlib.loads(proto.ask_request("T-1", "m5pro Linux", "MacBookPro", "0123456789ab", items))
        apple_only = {"SenderRecordData", "SenderIdentityAuthTag", "FileIcon"}
        self.assertEqual(set(mac) - apple_only, set(ours))
        self.assertEqual(ours["TransferID"], {"id": "T-1"})
        self.assertEqual(ours["TransferType"], {"files": {}})
        self.assertEqual(set(mac["Files"][0]), set(ours["Files"][0]))
        self.assertEqual(ours["Files"][0]["FileBomPath"], "./a.txt")
        back = proto.parse_ask(proto.ask_request("T-1", "m5pro Linux", "MacBookPro", "x", items))
        self.assertEqual(back.files[0]["size"], 5)

    def test_discover(self):
        mac = plistlib.loads(fx("macos27-discover-request.plist"))
        self.assertIn("DeviceSupportFlags", mac)
        r = plistlib.loads(proto.discover_response("m5pro Linux", "MacBookPro"))
        self.assertEqual(r["ReceiverComputerName"], "m5pro Linux")
        self.assertEqual(json.loads(r["ReceiverMediaCapabilities"])["Version"], 1)
        p = proto.parse_discover_response(proto.discover_response("Studio", "Mac Studio"))
        self.assertEqual((p["name"], proto.device_kind(p["model"])), ("Studio", "mac"))
        self.assertEqual(proto.device_kind("iPhone17,1"), "iphone")
        self.assertEqual(proto.device_kind(None), "unknown")
        self.assertEqual(plistlib.loads(proto.ask_response("n", "m"))["ReceiverComputerName"], "n")

    def test_chunked_and_response(self):
        body = b"x" * 70000
        enc = b"".join(b"%x\r\n" % len(c) + c + b"\r\n" for c in split(body, 3000)) + b"0\r\n\r\n"
        self.assertEqual(b"".join(proto.read_chunked(io.BytesIO(enc))), body)
        self.assertEqual(proto.read_body(io.BytesIO(enc), {"transfer-encoding": "chunked"}), body)
        with self.assertRaises(ValueError):
            proto.read_body(io.BytesIO(enc), {"transfer-encoding": "chunked"}, limit=1000)
        resp = (b"HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc")
        self.assertEqual(proto.read_response(io.BytesIO(resp))[0:1] + (proto.read_response(io.BytesIO(resp))[3],),
                         (200, b"abc"))


class MdnsTests(unittest.TestCase):
    def test_eui64(self):
        self.assertEqual(mdns.eui64_str("02:00:00:00:00:01"), "fe80::ff:fe00:1")
        self.assertEqual(mdns.eui64_str("3a:51:0c:8f:c0:98"), "fe80::3851:cff:fe8f:c098")
        self.assertEqual(awdl.eui64_of("3a:51:0c:8f:c0:98"), "fe80::3851:cff:fe8f:c098")

    def test_responder_packets(self):
        r = mdns.Responder("awdl0", "0123456789ab", "omarchy-012345", 8771)
        r._addr = lambda: mdns.eui64_ll("02:00:00:00:00:01")
        q = struct.pack(">HHHHHH", 0x1313, 0, 1, 0, 0, 0) + mdns.encode_name(mdns.STYPE) + struct.pack(">HH", 12, 0x8001)
        want, qu = r.wants(q)
        self.assertEqual((want, qu), ({"ptr"}, True))
        resp = r.build(want)
        recs = mdns.parse_records(resp)
        kinds = {(t, v if not isinstance(v, list) else tuple(v)) for _n, t, v, _ttl in recs}
        self.assertIn((mdns.T_PTR, "0123456789ab._airdrop._tcp.local"), kinds)
        self.assertIn((mdns.T_SRV, (8771, "omarchy-012345.local")), kinds)
        self.assertIn((mdns.T_TXT, ("flags=136",)), kinds)
        self.assertIn((mdns.T_AAAA, "fe80::ff:fe00:1"), kinds)
        bye = mdns.parse_records(r.build({"ptr"}, ttl=0))
        self.assertEqual([ttl for _n, t, _v, ttl in bye if t == mdns.T_PTR], [0])

    def test_unrelated_query_ignored(self):
        r = mdns.Responder("awdl0", "0123456789ab", "h", 8771)
        q = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + mdns.encode_name("_companion-link._tcp.local") + struct.pack(">HH", 12, 1)
        self.assertEqual(r.wants(q)[0], set())


DEBUGFS = """awdl=3 aci_debug=1 started=1 dev=awdl0 addr=02:00:00:00:00:01 carrier=1 up=1
tx ring 26 ff:ff:ff:ff:ff:ff: submitted 12 completed 12 failed 0 dropped 0
tx ring 27 3a:51:0c:8f:c0:98: submitted 40 completed 40 failed 0 dropped 0
peer 3a:51:0c:8f:c0:98: 17 frames, last 176 ms ago, rssi -18, sequence 0f03, EDR 1, VHT 1
  sync 176 ms ago: master 42:7c:82:e4:e9:bf distance 1 metric 537 (election v2), aw 21072 period 16 length 16
peer 76:a2:2f:1c:29:8f: 11 frames, last 680 ms ago, rssi -51, sequence 0f03, EDR 1, VHT 1
  sync 680 ms ago: master 42:7c:82:e4:e9:bf distance 1 metric 537 (election v2), aw 21041 period 16 length 16
peer 42:7c:82:e4:e9:bf: 4 frames, last 380 ms ago, rssi -36, sequence 0f03, EDR 1, VHT 1
  sync 380 ms ago: master 42:7c:82:e4:e9:bf distance 0 metric 537 (election v2), aw 21060 period 16 length 16
peer 1e:7f:d8:80:74:d4: 2 frames, last 200000 ms ago, rssi -28, sequence 0f03, EDR 1, VHT 1
sync: awdl_sync=1 self metric 65, programmed 1 times (last 0, 1672 ms ago), parent 3a:51:0c:8f:c0:98 master 42:7c:82:e4:e9:bf
aw: 31 events; last: kind 0 sequence 21068 channel 6 master 42:7c:82:e4:e9:bf sync 42:7c:82:e4:e9:bf
"""


class AwdlTests(unittest.TestCase):
    def test_parse_debugfs(self):
        p = awdl.parse_probe_awdl(DEBUGFS)
        self.assertTrue(p["started"])
        self.assertEqual([x["mac"] for x in p["peers"]][:3], ["3a:51:0c:8f:c0:98", "76:a2:2f:1c:29:8f", "42:7c:82:e4:e9:bf"])
        self.assertEqual(p["peers"][0]["master"], "42:7c:82:e4:e9:bf")
        self.assertEqual(p["own"], {"parent": "3a:51:0c:8f:c0:98", "master": "42:7c:82:e4:e9:bf"})
        self.assertEqual(p["rings_bound"], 1)
        self.assertIsNone(p["forced"])

    def test_sync_pin_choice(self):
        b = awdl.ProbeBackend("/nonexistent")
        cmds = []
        b._debugfs = lambda: DEBUGFS
        b._cmd = cmds.append
        b.tick()
        self.assertEqual(cmds, ["sync 42:7c:82:e4:e9:bf"])
        b.tick()                                      # rate-limited, and already pinned
        self.assertEqual(len(cmds), 1)

    def test_neighbours_age(self):
        n = awdl.Neighbours("awdl0", 120)
        calls = []
        awdl._sh_orig = awdl._sh
        try:
            awdl._sh = lambda cmd, **kw: (calls.append(cmd), type("R", (), {"returncode": 0})())[1]
            peers = [{"mac": x["mac"], "age_ms": x["age_ms"]} for x in awdl.parse_probe_awdl(DEBUGFS)["peers"]]
            n.update(peers)
            added = sorted(c[4] for c in calls if c[3] == "replace")
            self.assertEqual(added, sorted(["fe80::3851:cff:fe8f:c098", "fe80::74a2:2fff:fe1c:298f", "fe80::407c:82ff:fee4:e9bf"]))
            calls.clear()
            n.update([])
            self.assertEqual(len([c for c in calls if c[3] == "del"]), 3)
        finally:
            awdl._sh = awdl._sh_orig

    def test_netlink_attrs(self):
        a = awdl._nla(awdl.A_MAC, bytes(6)) + awdl._nla(awdl.A_RUNNING, b"\x01") + \
            awdl._nla(awdl.A_RINGS_FREE, struct.pack("<I", 5)) + awdl._nla(awdl.A_IFNAME, b"awdl0\0")
        st = awdl.KernelBackend._state(awdl._attrs(a))
        self.assertEqual(st, {"running": True, "mac": "00:00:00:00:00:00", "ifname": "awdl0", "rings_free": 5})


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def tcp_pair():
    """(client, server) ends of a loopback TCP connection."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    cl = socket.create_connection(srv.getsockname())
    sv, _ = srv.accept()
    srv.close()
    return cl, sv


def reset_close(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    sock.close()


class PeerGoneTests(unittest.TestCase):
    def test_open_connection_is_not_gone(self):
        cl, sv = tcp_pair()
        self.addCleanup(cl.close)
        self.addCleanup(sv.close)
        self.assertFalse(receiver.peer_gone(sv))
        cl.sendall(b"unread data")                      # data in front is not "gone", and is left unread
        time.sleep(0.1)
        self.assertFalse(receiver.peer_gone(sv))
        self.assertEqual(sv.recv(100), b"unread data")

    def test_closed_and_reset(self):
        for how in (lambda c: c.close(), reset_close):
            cl, sv = tcp_pair()
            self.addCleanup(sv.close)
            how(cl)
            self.assertTrue(wait_for(lambda: receiver.peer_gone(sv)))

    def test_closed_after_unread_data(self):
        """A peer that wrote something and closed (an upload that was sent whole, then cancelled) is gone."""
        if not getattr(select, "POLLRDHUP", 0):
            self.skipTest("needs POLLRDHUP (Linux); other hosts only see a FIN with nothing in front of it")
        cl, sv = tcp_pair()
        self.addCleanup(sv.close)
        cl.sendall(b"x" * 1000)
        cl.close()
        self.assertTrue(wait_for(lambda: receiver.peer_gone(sv)))


class AskSlotTests(unittest.TestCase):
    def slot(self, timeout=30):
        return receiver.AskSlot(proto.parse_ask(fx("macos27-ask-request.plist"), "fe80::1"), "fe80::1", timeout)

    def test_first_decision_wins(self):
        s = self.slot()
        self.assertTrue(s.decide("cancelled"))
        self.assertFalse(s.decide("accepted"))
        self.assertEqual(s.result, "cancelled")
        s = self.slot()
        self.assertTrue(s.decide("accepted"))
        self.assertFalse(s.decide("cancelled"))

    def test_gone_cancels_the_ask(self):
        s = self.slot()
        polls = []
        with mock.patch.object(receiver, "POLL", 0.01):
            self.assertEqual(s.wait(gone=lambda: polls.append(1) or len(polls) > 3), "cancelled")
        self.assertEqual(s.result, "cancelled")

    def test_answer_ends_the_wait_and_timeout_decides(self):
        s = self.slot()
        threading.Timer(0.05, s.decide, ["accepted"]).start()
        self.assertEqual(s.wait(gone=lambda: False), "accepted")
        self.assertEqual(self.slot(timeout=0.05).wait(), "timeout")
        self.assertEqual(self.slot(timeout=0.05).wait(gone=lambda: False), "timeout")


class ReceiverHarness(unittest.TestCase):
    """A real Daemon + Receiver over loopback TLS (no AWDL): the sender's side of /Ask and /Upload is played here."""

    TID = "E607E079-C3F5-49A9-8564-E4A8AF22BA4E"        # the TransferID in the macOS 27 /Ask capture

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        run, state = os.path.join(self.tmp.name, "run"), os.path.join(self.tmp.name, "state")
        os.makedirs(run)
        for name, value in (("RUN_DIR", run), ("STATE_DIR", state), ("STATE_FILE", os.path.join(run, "state.json")),
                            ("SOCKET", os.path.join(run, "control.sock"))):
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.cfg = config.load(os.path.join(self.tmp.name, "no-such.conf"))
        self.cfg["ask_timeout"] = "30"
        self.extracted = []
        p = mock.patch.object(receiver, "extract_as", lambda *a, **k: self.extracted.append(a) or ([], 0))
        p.start()
        self.addCleanup(p.stop)
        self.listener = None

    def start(self, ask_timeout=None):
        if ask_timeout:
            self.cfg["ask_timeout"] = str(ask_timeout)
        self.d = daemon.Daemon(self.cfg)
        self.rx = self.d.rx = receiver.Receiver(self.cfg, "lo", 0, self.d.cert, self.d.key, self.d)
        self.rx.running = True                          # start() without the socket: the tests accept by hand
        self.threads = []
        self.addCleanup(self.join_threads)              # after rx.stop and the client sockets, before the patches end
        self.addCleanup(self.rx.stop)
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.addCleanup(self.listener.close)
        a, b = socket.socketpair()                      # the daemon's subscribers get their events on this one
        self.d.subs.append(a)
        self.evs = []
        threading.Thread(target=lambda: [self.evs.append(json.loads(line)) for line in b.makefile("rb")],
                         daemon=True).start()
        self.addCleanup(lambda: (a.close(), b.close()))

    def connect(self):
        tcp = socket.create_connection(self.listener.getsockname())
        raw, addr = self.listener.accept()
        self.assertTrue(self.rx.conns.acquire(blocking=False))
        t = threading.Thread(target=self.rx._serve, args=(raw, addr), daemon=True)
        t.start()
        self.threads.append(t)
        c = self.d.ctx.wrap_socket(tcp)                 # the TLS handshake runs against the receiver's thread
        self.addCleanup(c.close)
        return c

    def join_threads(self):
        for t in self.threads:
            t.join(10)
            self.assertFalse(t.is_alive(), "a receiver thread is still running")

    def post(self, c, path, body=b"", **headers):
        h = [f"POST {path} HTTP/1.1", f"Content-Length: {len(body)}"] + [f"{k}: {v}" for k, v in headers.items()]
        c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body)

    def status(self, c, timeout=5):
        """Status of the response on C, None when the connection ended without one."""
        c.settimeout(timeout)
        try:
            data = c.recv(4096)
        except (OSError, ssl.SSLError):
            return None
        return int(data.split()[1]) if data.startswith(b"HTTP/1.1") else None

    def ask(self):
        """The macOS capture's /Ask on a new connection; returns (connection, ask id once it is pending)."""
        c = self.connect()
        self.post(c, "/Ask", fx("macos27-ask-request.plist"))
        self.assertTrue(wait_for(lambda: self.d.state["pending_asks"]), "the ask never became pending")
        return c, self.d.state["pending_asks"][0]["id"]

    def upload(self):
        c = self.connect()
        self.post(c, "/Upload", fx("macos27-upload-2.x-dvzip"), TransferID=self.TID, TotalBytes=70,
                  **{"Content-Type": "application/x-dvzip"})
        time.sleep(0.3)                                 # the receiver is now holding it until the answer
        return c

    def closed_events(self, ask_id):
        return [e["result"] for e in list(self.evs) if e.get("event") == "ask_closed" and e["id"] == ask_id]

    def assert_dropped(self, ask_id, result):
        """Not pending any more, prompt closed, transfer finished, late answers refused, nothing saved."""
        self.assertTrue(wait_for(lambda: not self.d.state["pending_asks"]), "still in pending_asks")
        self.assertEqual(self.rx.pending(), [])
        self.assertTrue(wait_for(lambda: self.closed_events(ask_id)), "no ask_closed event")
        self.assertEqual(self.closed_events(ask_id), [result])
        t = self.d.state["transfers"][0]
        self.assertEqual((t["direction"], t["state"]), ("in", "cancelled" if result == "cancelled" else "declined"))
        self.assertTrue(t["finished"])
        for accept in (True, False):
            ok, err = self.d.answer(ask_id, accept)
            self.assertFalse(ok)
            self.assertEqual(err, "cancelled by the sender" if result == "cancelled" else "already answered")
        self.assertEqual(self.extracted, [])
        self.assertEqual([x["state"] for x in self.d.state["transfers"] if x["state"] in ("done", "failed")], [])

    def end_connection(self, c, how):
        if how == "reset":
            reset_close(c)
        elif how == "close_notify":
            c.settimeout(0.3)
            try:
                c.unwrap()                              # sends close_notify, then waits for ours: it times out
            except (OSError, ssl.SSLError):
                pass
            c.close()
        else:
            c.close()



@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command (the daemon makes its certificate with it)")
class IncomingAskTests(ReceiverHarness):
    def cancel_case(self, how):
        self.start()
        c, ask_id = self.ask()
        up = self.upload()                              # the whole upload is already in, as macOS sends it
        t0 = time.monotonic()
        self.end_connection(c, how)
        self.assertTrue(wait_for(lambda: not self.d.state["pending_asks"], 3), "the ask stayed pending")
        self.assertLess(time.monotonic() - t0, 3)       # well before the 30 s timeout
        self.assert_dropped(ask_id, "cancelled")
        self.assertEqual(self.status(up), 403)          # the held upload is refused, not saved later
        self.assertEqual(self.extracted, [])

    def test_sender_closes_the_ask_connection(self):
        self.cancel_case("close")

    def test_sender_resets_the_ask_connection(self):
        self.cancel_case("reset")

    def test_sender_closes_with_close_notify(self):
        if not getattr(select, "POLLRDHUP", 0):
            self.skipTest("needs POLLRDHUP (Linux): a close_notify is unread in front of the FIN")
        self.cancel_case("close_notify")

    def test_late_accept_is_refused_over_the_control_socket_path(self):
        """The daemon's `answer` (CLI accept, agent click, shell panel) says why."""
        self.start()
        c, ask_id = self.ask()
        c.close()
        self.assertTrue(wait_for(lambda: not self.d.state["pending_asks"], 3))
        self.assertEqual(self.d.answer(ask_id, True), (False, "cancelled by the sender"))
        self.assertEqual(self.d.answer(None, True)[0], False)           # nothing left to default to

    def test_timeout_drops_the_ask(self):
        self.start(ask_timeout=1)
        c, ask_id = self.ask()
        self.assertTrue(wait_for(lambda: not self.d.state["pending_asks"], 4))
        self.assertEqual(self.status(c), 403)
        self.assert_dropped(ask_id, "timeout")

    def test_accept_still_works_while_the_sender_waits(self):
        self.start()
        c, ask_id = self.ask()
        time.sleep(1.2)                                 # several liveness checks pass; the sender is still there
        self.assertEqual(len(self.d.state["pending_asks"]), 1)
        self.assertEqual(self.d.answer(ask_id, True), (True, None))
        self.assertEqual(self.status(c), 200)
        self.assertTrue(wait_for(lambda: self.closed_events(ask_id) == ["accepted"]))
        self.assertEqual(self.d.state["transfers"][0]["state"], "waiting")

    def test_receive_off_drops_a_pending_ask(self):
        """Stopping the receiver (receive off, window over, suspend) with an ask pending closes it and does not hang."""
        self.start()
        c, ask_id = self.ask()
        t = threading.Thread(target=self.rx.stop, daemon=True)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "stop() hung with an ask pending")
        self.assertTrue(wait_for(lambda: self.closed_events(ask_id)))
        self.assertEqual(self.closed_events(ask_id), ["declined"])
        self.assertEqual(self.d.state["pending_asks"], [])
        self.assertEqual(self.status(c), 403)

    def test_decline_still_works(self):
        self.start()
        c, ask_id = self.ask()
        self.assertEqual(self.d.answer(ask_id, False), (True, None))
        self.assertEqual(self.status(c), 403)
        self.assertEqual(self.d.state["transfers"][0]["state"], "declined")
        self.assertEqual(self.d.answer(ask_id, True), (False, "already answered"))

    def test_a_dropped_upload_connection_alone_keeps_the_ask(self):
        """Only the /Ask connection speaks for the sender: a held /Upload that ends does not cancel the ask."""
        self.start()
        c, ask_id = self.ask()
        up = self.upload()
        up.close()
        time.sleep(1.2)
        self.assertEqual([a["id"] for a in self.d.state["pending_asks"]], [ask_id])
        self.assertEqual(self.d.answer(ask_id, False), (True, None))
        self.assertEqual(self.extracted, [])

    def test_new_ask_from_the_same_sender_after_a_cancel(self):
        """The cancelled ask no longer blocks that sender's next /Ask ("another ask is pending") for 60 s."""
        self.start()
        c, first = self.ask()
        c.close()
        self.assertTrue(wait_for(lambda: not self.d.state["pending_asks"], 3))
        c2, second = self.ask()
        self.assertNotEqual(first, second)
        self.assertEqual([a["id"] for a in self.d.state["pending_asks"]], [second])


class FakeBackend:
    name, iface, does_neighbours = "fake", "lo", True

    def __init__(self):
        self.stopped = 0

    def running(self):
        return not self.stopped

    def stop(self):
        self.stopped += 1


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command (the daemon makes its certificate with it)")
class ReceiverStopTests(ReceiverHarness):
    """Receiver.stop()/drain() and the daemon's receive window: idle and pre-warmed connections are shut at once, an
    accepted upload in flight may finish when the window ends (bounded), suspend cuts everything."""

    BODY = fx("macos27-upload-2.x-dvzip")

    def setUp(self):
        super().setUp()
        self.uploads = []

        def extract(pw, ctype, chunks, tag, reader=None):   # reads the whole body (a Content-Length one)
            data = b"".join(chunks)
            self.uploads.append(data)
            return [os.path.join(pw.pw_dir, "Downloads", "x.txt")], len(data)
        for p in (mock.patch.object(receiver, "extract_as", extract),
                  mock.patch.object(daemon.Daemon, "owner", lambda d: __import__("pwd").getpwuid(os.getuid())),
                  mock.patch.object(daemon.ble, "stop", lambda: None),
                  mock.patch.object(receiver, "CLOSE_WAIT", 0.2)):
            p.start()
            self.addCleanup(p.stop)

    def live(self, phase):
        return [c for c in list(self.rx.live) if c.phase == phase]

    def ended(self, c, timeout=3):
        """True when the receiver closed C (EOF or error on read)."""
        c.settimeout(timeout)
        try:
            return c.recv(4096) == b""
        except (OSError, ssl.SSLError) as e:
            return not isinstance(e, (socket.timeout, TimeoutError))

    def accepted_upload(self, first):
        """An accepted ask, and its /Upload with only FIRST bytes of the body sent so far."""
        c, ask_id = self.ask()
        self.assertEqual(self.d.answer(ask_id, True), (True, None))
        self.assertEqual(self.status(c), 200)
        up = self.connect()
        h = ["POST /Upload HTTP/1.1", f"Content-Length: {len(self.BODY)}", f"TransferID: {self.TID}",
             "TotalBytes: 70", "Content-Type: application/x-dvzip"]
        up.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + self.BODY[:first])
        self.assertTrue(wait_for(lambda: self.live("upload")), "the upload never started")
        return up

    # task: the stale-prompt fix over the air (airdrop-16): macOS's Cancel RST was lost, keepalive finds the sender gone
    def test_waiting_ask_connection_has_keepalive(self):
        self.start()
        c, ask_id = self.ask()
        (conn,) = self.live("ask")
        s = conn.sock
        self.assertEqual(s.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0, True)
        self.assertEqual(s.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT), receiver.KEEPALIVE[2])
        self.assertEqual(s.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL), receiver.KEEPALIVE[1])
        self.d.answer(ask_id, False)

    def test_peer_gone_after_failed_keepalive(self):
        """A socket whose keepalive gave up reports an error: peer_gone() sees it (simulated with SO_ERROR via RST)."""
        cl, sv = tcp_pair()
        self.addCleanup(sv.close)
        reset_close(cl)
        self.assertTrue(wait_for(lambda: receiver.peer_gone(sv)))

    # task: stop() really shuts live connections (the raw socket used to be detached by wrap_socket)
    def test_stop_shuts_an_idle_prewarmed_connection(self):
        self.start()
        c = self.connect()
        c.sendall(b"")                                   # handshake done, no request: a pre-warmed connection
        self.assertTrue(wait_for(lambda: self.live("idle")))
        t0 = time.monotonic()
        self.assertEqual(self.rx.stop(grace=60), 0)
        self.assertTrue(self.ended(c), "the idle connection stayed open")
        self.assertLess(time.monotonic() - t0, 3)
        self.assertTrue(wait_for(lambda: not self.rx.live))

    def test_stop_cuts_a_handshake(self):
        self.start()
        tcp = socket.create_connection(self.listener.getsockname())
        self.addCleanup(tcp.close)
        raw, addr = self.listener.accept()
        self.assertTrue(self.rx.conns.acquire(blocking=False))
        t = threading.Thread(target=self.rx._serve, args=(raw, addr), daemon=True)
        t.start()
        self.threads.append(t)
        self.assertTrue(wait_for(lambda: self.live("handshake")))
        self.rx.stop()
        t.join(3)
        self.assertFalse(t.is_alive(), "the handshake was not cut (20 s handshake timeout)")

    def test_connection_descriptor_is_closed(self):
        """The finished connection's descriptor is closed (it leaked in CLOSE-WAIT before, airdrop-16)."""
        self.start()
        c = self.connect()
        self.assertTrue(wait_for(lambda: self.live("idle")))
        (conn,) = self.live("idle")
        tls = conn.sock
        c.close()
        self.assertTrue(wait_for(lambda: not self.rx.live))
        self.assertEqual(tls.fileno(), -1)

    def test_window_end_lets_an_upload_in_flight_finish(self):
        self.start()
        up = self.accepted_upload(10)
        idle = self.connect()                            # another pre-warmed connection of the same sender
        self.assertTrue(wait_for(lambda: len(self.live("idle")) == 1))
        self.assertGreaterEqual(self.rx.stop(grace=5), 1)
        self.assertTrue(self.rx.busy_now())
        time.sleep(0.3)
        self.assertEqual(len(self.live("upload")), 1, "the upload was cut")
        done = []
        t = threading.Thread(target=lambda: done.append(self.rx.drain(5)), daemon=True)
        t.start()
        up.sendall(self.BODY[10:])
        self.assertEqual(self.status(up), 200)
        t.join(5)
        self.assertEqual(done, [True])
        self.assertEqual(self.uploads, [self.BODY])
        self.assertEqual(self.d.state["transfers"][0]["state"], "done")
        self.assertTrue(self.ended(idle))

    def test_window_end_upload_cut_after_the_grace(self):
        self.start()
        up = self.accepted_upload(10)
        self.rx.stop(grace=5)
        t0 = time.monotonic()
        self.assertFalse(self.rx.drain(0.5))
        self.assertLess(time.monotonic() - t0, 2)
        self.assertTrue(self.ended(up))
        self.assertTrue(wait_for(lambda: self.d.state["transfers"][0]["state"] == "failed"))
        self.assertEqual(self.uploads, [])

    def test_immediate_stop_cuts_an_upload(self):
        self.start()
        up = self.accepted_upload(10)
        t0 = time.monotonic()
        self.rx.stop(grace=0)
        self.assertTrue(self.ended(up))
        self.assertLess(time.monotonic() - t0, 2)
        self.assertTrue(wait_for(lambda: self.d.state["transfers"][0]["state"] == "failed"))

    def daemon_receiving(self):
        self.start()
        self.d.backend = FakeBackend()
        self.d.holders = {"receive"}
        self.d.state.update(mode="receive", receive_until=time.time() + 1, awdl="up")
        return self.accepted_upload(10)

    def test_daemon_window_over_keeps_awdl_for_the_upload(self):
        up = self.daemon_receiving()
        with mock.patch.object(daemon, "UPLOAD_GRACE", 5):
            self.d.receive_off("receive window over")
            self.assertEqual(self.d.state["mode"], "off")
            self.assertIs(self.d.draining, self.rx)
            self.assertEqual(self.d.holders, {"drain"})
            self.assertEqual(self.d.backend.stopped, 0, "AWDL stopped under the upload")
            up.sendall(self.BODY[10:])
            self.assertEqual(self.status(up), 200)
            self.assertTrue(wait_for(lambda: self.d.backend.stopped == 1), "AWDL not released after the upload")
        self.assertIsNone(self.d.draining)
        self.assertEqual(self.d.state["transfers"][0]["state"], "done")

    def test_daemon_suspend_cuts_everything_at_once(self):
        up = self.daemon_receiving()
        t0 = time.monotonic()
        self.d.suspend("system suspend")
        self.assertTrue(self.ended(up))
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(self.d.backend.stopped, 1)
        self.assertTrue(wait_for(lambda: self.d.state["transfers"][0]["state"] == "failed"))

    def test_daemon_suspend_during_the_grace_cuts_the_upload(self):
        up = self.daemon_receiving()
        with mock.patch.object(daemon, "UPLOAD_GRACE", 30):
            self.d.receive_off("receive window over")
            self.assertIs(self.d.draining, self.rx)
            self.d.suspend("system suspend")
            self.assertTrue(self.ended(up))
            self.assertTrue(wait_for(lambda: self.d.draining is None))
        self.assertEqual(self.d.backend.stopped, 1)


def macos_body(members, stored_if_larger=True):
    """A dvzip upload body as macOS 27 writes it: the odc cpio ("." first, one piece per entry, files over 64 KB in
    64 KB pieces) with each piece in its own record, stored (top bit) when zlib does not shrink it."""
    out = []
    for piece in archive.cpio_stream(members):
        z = zlib.compress(piece, 6)
        if stored_if_larger and len(z) >= len(piece):
            out.append(struct.pack(">I", archive.STORED | len(piece)) + piece)
        else:
            out.append(struct.pack(">I", len(z)) + z)
    return b"".join(out)


def macos_chunks(body):
    """BODY in HTTP chunks as the Studio's sharingd frames it (airdrop-18 trace): 128 KiB writes go out as 131058,
    13 and 1 byte chunks, the rest in one or two chunks. No terminator: the caller decides whether it comes."""
    sizes, left = [], len(body)
    while left > 131072:
        sizes += [131058, 13, 1]
        left -= 131072
    if left > 67625:
        sizes += [67625, left - 67625]
    elif left:
        sizes.append(left)
    out, i = [], 0
    for n in sizes:
        out.append(b"%X\r\n" % n + body[i:i + n] + b"\r\n")
        i += n
    return out


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command (the daemon makes its certificate with it)")
class UploadEndTests(ReceiverHarness):
    """airdrop-18: the end of a macOS 27 upload. The body is chunked and sharingd sends the terminating zero-length
    chunk in the TLS record of the last data, or not at all (7 of 16 Studio uploads); it then waits for our answer
    and only closes (close_notify, FIN) after it. The
    receiver must answer as soon as the archive is complete (cpio trailer + the rest of its dvzip record), with the
    real extractor, and never before."""

    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(os.path.join(self.home, "Downloads"))
        pw = __import__("pwd").struct_passwd(("me", "x", os.getuid(), os.getgid(), "", self.home, "/bin/sh"))
        extract = ("import sys; sys.path.insert(0, %r); from omarchy_airdrop.archive import _main; "
                   "sys.exit(_main(sys.argv[1:]))" % LIB)
        for p in (mock.patch.object(receiver, "extract_as", REAL_EXTRACT_AS),
                  mock.patch.object(receiver, "EXTRACT", extract),
                  mock.patch.object(daemon.Daemon, "owner", lambda d: pw),
                  mock.patch.object(daemon.ble, "stop", lambda: None),
                  mock.patch.object(receiver, "CLOSE_WAIT", 0.3)):
            p.start()
            self.addCleanup(p.stop)
        self.src = os.path.join(self.tmp.name, "src")
        os.makedirs(self.src)

    def accepted(self):
        c, ask_id = self.ask()
        self.assertEqual(self.d.answer(ask_id, True), (True, None))
        self.assertEqual(self.status(c), 200)
        up = self.connect()
        return up

    def headers(self, up, total, chunked=True, length=0):
        h = ["POST /Upload HTTP/1.1", "User-Agent: AirDrop/1.0", f"TotalBytes: {total}",
             "Content-Type: application/x-dvzip", f"TransferID: {self.TID}", "Connection: keep-alive",
             "Transfer-Encoding: chunked" if chunked else f"Content-Length: {length}"]
        up.sendall(("\r\n".join(h) + "\r\n\r\n").encode())

    def answered_in(self, up, timeout=5):
        """(status, seconds) of the answer to the upload, timed from now."""
        t0 = time.monotonic()
        st = self.status(up, timeout)
        return st, time.monotonic() - t0

    def items(self, *paths):
        return archive.scan(list(paths))

    def text_file(self, name="studio-to-mbp-r1.txt", n=300000):
        path = os.path.join(self.src, name)
        wr(path, __import__("base64").encodebytes(os.urandom(n)))      # 405 KB, as tests/e2e-studio.sh makes it
        return path

    def assert_saved(self, path):
        got = os.path.join(self.home, "Downloads", os.path.basename(path))
        if os.path.isdir(path):
            for root, _dirs, files in os.walk(path):
                for f in files:
                    rel = os.path.relpath(os.path.join(root, f), path)
                    self.assertEqual(rd(os.path.join(got, rel)), rd(os.path.join(root, f)), rel)
        else:
            self.assertEqual(hashlib.sha256(rd(got)).hexdigest(), hashlib.sha256(rd(path)).hexdigest())
        self.assertEqual([n for n in os.listdir(os.path.join(self.home, "Downloads")) if n.startswith(".")], [])
        self.assertTrue(wait_for(lambda: self.d.state["transfers"][0]["state"] == "done"))

    def send_without_terminator(self, path):
        self.start()
        sc = self.items(path)
        body = macos_body(sc["members"])
        up = self.accepted()
        self.headers(up, sc["bytes"])
        for c in macos_chunks(body):
            up.sendall(c)
        return up

    def test_answered_without_the_chunked_terminator(self):
        """The Studio's 400 KB text upload whose terminator never comes (rd3/rd4/rd6): 200 at once, not after 30 s."""
        path = self.text_file()
        up = self.send_without_terminator(path)
        st, secs = self.answered_in(up)
        self.assertEqual(st, 200)
        self.assertLess(secs, 2)
        self.assert_saved(path)

    def test_photo_like_and_folder_without_terminator(self):
        """Stored records (random data, as photos and videos are) and a folder with a subfolder: same."""
        for name in ("IMG_0001.HEIC", "Folder"):
            with self.subTest(name):
                self.tearDown_rx()
                if name == "Folder":
                    path = os.path.join(self.src, name)
                    os.makedirs(os.path.join(path, "sub"))
                    wr(os.path.join(path, "a.txt"), b"hello\n")
                    wr(os.path.join(path, "sub", "b.bin"), os.urandom(200000))
                    wr(os.path.join(path, "sub", "empty"), b"")
                else:
                    path = os.path.join(self.src, name)
                    wr(path, os.urandom(5 << 20))
                up = self.send_without_terminator(path)
                st, secs = self.answered_in(up)
                self.assertEqual(st, 200)
                self.assertLess(secs, 2)
                self.assert_saved(path)

    def ended(self, c, timeout=3):
        c.settimeout(timeout)
        try:
            return c.recv(4096) == b""
        except (OSError, ssl.SSLError) as e:
            return not isinstance(e, (socket.timeout, TimeoutError))

    def tearDown_rx(self):
        """Between subtests: a fresh daemon and receiver (start() makes them)."""
        if getattr(self, "rx", None) is not None:
            self.rx.stop()
            self.join_threads()

    def test_terminator_right_away_or_late(self):
        """When the terminator does come (with the last data, as macOS sends it, or late), the answer is the same and
        is not held for it; what the sender sends after our answer is read, not reset."""
        for delay in (0, 0.15):                         # 0.15 s: after our answer, inside CLOSE_WAIT (0.3 s here)
            with self.subTest(delay=delay):
                self.tearDown_rx()
                path = self.text_file(f"t{delay}.txt")
                up = self.send_without_terminator(path)
                t = threading.Timer(delay, lambda u=up: u.sendall(b"0\r\n\r\n"))
                t.start()
                st, secs = self.answered_in(up)
                t.join()
                self.assertEqual(st, 200)
                self.assertLess(secs, 2)
                self.assert_saved(path)
                self.assertTrue(self.ended(up), "the receiver did not close after the terminator")

    def test_content_length_body(self):
        self.start()
        path = self.text_file()
        sc = self.items(path)
        body = macos_body(sc["members"])
        up = self.accepted()
        self.headers(up, sc["bytes"], chunked=False, length=len(body))
        up.sendall(body)
        st, secs = self.answered_in(up)
        self.assertEqual((st, secs < 2), (200, True))
        self.assert_saved(path)

    def test_not_answered_before_the_last_record_is_in(self):
        """The final dvzip record (the trailer's) still arriving: no answer until its last byte, then at once."""
        self.start()
        path = self.text_file()
        sc = self.items(path)
        body = macos_body(sc["members"])
        up = self.accepted()
        self.headers(up, sc["bytes"])
        raw = b"".join(macos_chunks(body))
        up.sendall(raw[:-6])                            # the last record minus its last 4 bytes (zlib's adler32)
        self.assertIsNone(self.status(up, 1.0), "answered before the archive was complete")
        self.assertEqual(self.d.state["transfers"][0]["state"], "uploading")
        up.sendall(raw[-6:])
        st, secs = self.answered_in(up)
        self.assertEqual((st, secs < 2), (200, True))
        self.assert_saved(path)

    def test_truncated_upload_is_not_saved(self):
        """Data stops before the trailer (AWDL lost the rest): after the no-data timeout the upload fails, nothing is
        saved, no staging folder is left."""
        self.start()
        path = self.text_file()
        sc = self.items(path)
        body = macos_body(sc["members"])
        up = self.accepted()
        self.headers(up, sc["bytes"])
        raw = b"".join(macos_chunks(body))
        with mock.patch.object(receiver, "NO_DATA", 1):
            up.sendall(raw[:len(raw) // 2])
            st, secs = self.answered_in(up, 5)
        self.assertEqual(st, 500)
        self.assertTrue(wait_for(lambda: self.d.state["transfers"][0]["state"] == "failed"))
        self.assertEqual(os.listdir(os.path.join(self.home, "Downloads")), [])

    def test_sock_reader(self):
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        r = receiver.SockReader(b)
        a.sendall(b"POST /Upload HTTP/1.1\r\nA: b\r\n\r\n1FFF2\r\nxyz")
        self.assertEqual(r.readline(8192), b"POST /Upload HTTP/1.1\r\n")
        self.assertEqual(r.readline(8192), b"A: b\r\n")
        self.assertEqual(r.readline(8192), b"\r\n")
        self.assertEqual(r.readline(3), b"1FF")
        self.assertEqual(r.readline(1024), b"F2\r\n")
        self.assertEqual(r.read(100), b"xyz")           # what is there, without waiting for 100 bytes
        calls = []
        r.wait = lambda: calls.append(1)
        a.sendall(b"ab")
        self.assertEqual(r.read(1), b"a")
        self.assertEqual(r.read(5), b"b")               # buffered: no wait, no recv
        self.assertEqual(len(calls), 1)
        a.close()
        self.assertEqual(r.read(5), b"")
        self.assertEqual(r.readline(10), b"")


VCF = """BEGIN:VCARD
VERSION:3.0
N:Doe;Jane;;;
FN:Jane Doe
item1.EMAIL;type=INTERNET;type=pref:Jane.Doe@Example.COM
TEL;type=CELL;type=VOICE;type=pref:(555) 123-4567
TEL;TYPE=HOME:+44 20 7946 0958
NOTE:a long note that is folded
  onto a second line
END:VCARD
BEGIN:VCARD
VERSION:2.1
N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:M=C3=BCller;J=C3=BCrgen
TEL;VALUE=uri:tel:+49-30-1234567;ext=12
END:VCARD
BEGIN:VCARD
VERSION:4.0
FN:No identifiers
END:VCARD
BEGIN:VCARD
VERSION:4.0
EMAIL:mailto:solo@example.org
END:VCARD
"""


def openssl(*args, stdin=None):
    return subprocess.run(["openssl", *args], input=stdin, capture_output=True, check=True).stdout


class FakePKI:
    """A root, an intermediate (stands in for Apple's AAI2) and signers, made with openssl for the record tests."""

    def __init__(self, d):
        self.d = d
        self.root = self.ca("root", None)
        self.inter = self.ca("inter", self.root)
        self.other = self.ca("other", self.root)           # another intermediate under the same root

    def path(self, name):
        return os.path.join(self.d, name)

    def key(self, name):
        openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", self.path(name + ".key"))

    def ca(self, name, parent, cn=None, ca=True):
        self.key(name)
        cn = cn or f"Test {name}"
        ext = self.path(name + ".ext")
        with open(ext, "w") as f:
            f.write("basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n" if ca else
                    "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n")
        if parent is None:
            openssl("req", "-x509", "-new", "-key", self.path(name + ".key"), "-subj", f"/CN={cn}", "-days", "30",
                    "-out", self.path(name + ".pem"), "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        else:
            csr = openssl("req", "-new", "-key", self.path(name + ".key"), "-subj", f"/CN={cn}")
            openssl("x509", "-req", "-CA", self.path(parent), "-CAkey", self.path(parent[:-4] + ".key"),
                    "-days", "30", "-extfile", ext, "-out", self.path(name + ".pem"), stdin=csr)
        return name + ".pem"

    def signer(self, name, parent, cn):
        return self.ca(name, parent, cn, ca=False)

    def record(self, signer, parent, content):
        return openssl("cms", "-sign", "-nodetach", "-binary", "-outform", "DER", "-signer", self.path(signer),
                       "-inkey", self.path(signer[:-4] + ".key"), "-certfile", self.path(parent), stdin=content)


def record_content(emails=(), phones=(), valid=None, raw=False):
    import datetime
    when = valid or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    h = (lambda x: hashlib.sha256(x.encode()).digest()) if raw else (lambda x: hashlib.sha256(x.encode()).hexdigest())
    return plistlib.dumps({"Version": 2, "altDsID": "000000.test", "encDsID": "x", "SuggestValidDuration": 2592000,
                           "ValidAsOf": when, "ValidatedEmailHashes": [h(e) for e in emails],
                           "ValidatedPhoneHashes": [h(p) for p in phones]})


class ContactsTests(unittest.TestCase):
    def test_parse_vcards(self):
        cards = contacts.parse_vcards(VCF)
        self.assertEqual([c["name"] for c in cards], ["Jane Doe", "Jürgen Müller", "solo@example.org"])
        self.assertEqual(cards[0]["emails"], ["Jane.Doe@Example.COM"])
        self.assertEqual(cards[0]["phones"], ["(555) 123-4567", "+44 20 7946 0958"])
        self.assertEqual(cards[1]["phones"], ["+49-30-1234567;ext=12"])
        self.assertEqual(cards[2]["emails"], ["solo@example.org"])

    def test_normalization(self):
        self.assertEqual(contacts.email_forms(" Jane.Doe@Example.COM "), ["jane.doe@example.com", "Jane.Doe@Example.COM"])
        self.assertEqual(contacts.phone_forms("(555) 123-4567"), ["15551234567", "+15551234567", "5551234567"])
        self.assertEqual(contacts.phone_forms("+1 555-123-4567")[:2], ["15551234567", "+15551234567"])
        self.assertEqual(contacts.phone_forms("011 44 20 7946 0958")[:2], ["442079460958", "+442079460958"])
        self.assertEqual(contacts.phone_forms("+49-30-1234567;ext=12")[:2], ["49301234567", "+49301234567"])
        self.assertEqual(contacts.phone_forms("030 1234567", "49")[:2], ["49301234567", "+49301234567"])
        self.assertEqual(contacts.phone_forms("0049 30 1234567", "49")[:2], ["49301234567", "+49301234567"])
        self.assertEqual(contacts.phone_forms("555 123 4567 x89")[:2], ["15551234567", "+15551234567"])
        self.assertEqual(contacts.phone_forms("n/a"), [])

    def test_book_file(self):
        with tempfile.TemporaryDirectory() as home:
            path = contacts.book_path(home)
            contacts.save_book(path, contacts.parse_vcards(VCF), "/x/all.vcf")
            self.assertEqual(stat_mode(path), 0o600)
            self.assertEqual(stat_mode(os.path.dirname(path)), 0o700)
            d = contacts.read_book(path, os.getuid())
            self.assertEqual((len(d["contacts"]), d["source"]), (3, "all.vcf"))
            with self.assertRaises(ValueError):
                contacts.read_book(path, os.getuid() + 1)          # someone else's file
            link = path + ".link"
            os.symlink(path, link)
            with self.assertRaises(ValueError):
                contacts.read_book(link)                           # never follow a link (the daemon reads as root)
            self.assertIsNone(contacts.read_book(os.path.join(home, "none")))

    def test_record_from_bodies(self):
        self.assertIsNone(contacts.record_from_body(b"not a plist"))
        self.assertIsNone(contacts.record_from_body(plistlib.dumps({"DeviceSupportFlags": 1})))
        redacted = contacts.record_from_body(fx("macos27-discover-request.plist"))   # placeholder, not DER
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(redacted)
        self.assertIsNotNone(contacts.record_from_body(fx("macos27-ask-request.plist")))

    def test_parse_content_defensive(self):
        hashes, when = contacts.parse_content(record_content(["a@b.c"], ["15551234567"]))
        self.assertEqual(hashes, {contacts.sha("a@b.c"), contacts.sha("15551234567")})
        hashes, _ = contacts.parse_content(record_content(["a@b.c"], raw=True))
        self.assertEqual(hashes, {contacts.sha("a@b.c")})
        import datetime
        utc = datetime.datetime(2026, 12, 6, 16, 55, 53)                # plistlib: naive, in UTC
        self.assertEqual(contacts.parse_content(record_content(["a@b.c"], valid=utc), now=1796576153 + 60)[1],
                         1796576153.0)                                    # whatever the local time zone is
        bad = plistlib.dumps({"ValidatedEmailHashes": ["zz", 3, "AB" * 32], "Other": [1]})
        self.assertEqual(contacts.parse_content(bad)[0], {"ab" * 32})
        import datetime
        old = datetime.datetime(2020, 1, 1)
        with self.assertRaises(contacts.RecordError):
            contacts.parse_content(record_content(["a@b.c"], valid=old))
        with self.assertRaises(contacts.RecordError):
            contacts.parse_content(b"<html>")


def stat_mode(path):
    return os.stat(path).st_mode & 0o777


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
class RecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pki = FakePKI(cls.tmp.name)
        cls.good = cls.pki.signer("sig", cls.pki.inter, "AppleIDValidationRecordSigning99")
        cls.wrong_cn = cls.pki.signer("sig2", cls.pki.inter, "Some Other Service")
        cls.wrong_ca = cls.pki.signer("sig3", cls.pki.other, "AppleIDValidationRecordSigning99")
        cls.anchor = cls.pki.path(cls.pki.inter)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rec(self, signer=None, parent=None, **kw):
        return self.pki.record(signer or self.good, parent or self.pki.inter,
                               record_content(kw.get("emails", ["jane.doe@example.com"]), kw.get("phones", [])))

    def test_pins_match_the_repo_certificates(self):
        anchor = contacts.pinned_anchor()
        self.assertTrue(anchor.endswith("apple-aai2-ca.pem"))
        root = os.path.join(contacts.CERT_DIR, "apple-root-ca.pem")
        r = subprocess.run(["openssl", "verify", "-CAfile", root, anchor], capture_output=True, text=True)
        self.assertIn("OK", r.stdout)                              # AAI2 is issued by Apple Root CA
        with tempfile.TemporaryDirectory() as d:
            for n in contacts.PINS:
                shutil.copy(os.path.join(contacts.CERT_DIR, n), d)
            shutil.copy(self.anchor, os.path.join(d, contacts.ANCHOR))           # swapped certificate
            with self.assertRaises(contacts.RecordError):
                contacts.pinned_anchor(d)

    def test_valid_record(self):
        r = contacts.verify_record(self.rec(phones=["15551234567"]), self.anchor)
        self.assertEqual(r.signer, "AppleIDValidationRecordSigning99")
        self.assertEqual(r.hashes, {contacts.sha("jane.doe@example.com"), contacts.sha("15551234567")})

    def test_forgeries_are_refused(self):
        blob = self.rec()
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(blob)                          # real Apple pins: our test CA is not Apple's
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(self.rec(self.wrong_cn), self.anchor)       # right CA, not a record signer
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(self.rec(self.wrong_ca, self.pki.other), self.anchor)  # same root, other CA
        tampered = bytearray(blob)
        i = bytes(blob).find(b"jane" if b"jane" in blob else b"Validated")
        tampered[i + 20] ^= 1
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(bytes(tampered), self.anchor)
        with self.assertRaises(contacts.RecordError):
            contacts.verify_record(b"\x30" + b"\x00" * 200, self.anchor)

    def gate(self, home, cards):
        pw = mock.Mock(pw_dir=home, pw_uid=os.getuid())
        if cards is not None:
            contacts.save_book(contacts.book_path(home), cards)
        return contacts.Gate(lambda: pw, "1", anchor=self.anchor, signer_prefix="AppleIDValidationRecordSigning")

    def test_gate(self):
        with tempfile.TemporaryDirectory() as home:
            g = self.gate(home, contacts.parse_vcards(VCF))
            body = lambda blob: plistlib.dumps({"SenderRecordData": blob, "DeviceSupportFlags": 1})
            self.assertEqual(g.allow(body(self.rec())), ("Jane Doe", None))            # email, any case in the vCard
            self.assertEqual(g.allow(body(self.rec(emails=[], phones=["15551234567"])))[0], "Jane Doe")
            self.assertEqual(g.allow(body(self.rec(emails=[], phones=["+49301234567"])))[0], "Jürgen Müller")
            self.assertEqual(g.allow(body(self.rec(emails=["x@y.z"]))), (None, "not in contacts"))
            self.assertEqual(g.allow(plistlib.dumps({"DeviceSupportFlags": 1})), (None, "no sender record"))
            self.assertIsNone(g.allow(body(self.rec(self.wrong_cn)))[0])
            self.assertIsNone(g.allow(fx("macos27-discover-request.plist"))[0])       # redacted capture
            self.assertEqual(g.info()["count"], 3)
            # the file changes: reloaded
            time.sleep(0.01)
            contacts.save_book(contacts.book_path(home), [{"name": "X", "emails": ["x@y.z"], "phones": []}])
            self.assertEqual(g.allow(body(self.rec(emails=["x@y.z"])))[0], "X")
            self.assertIsNone(g.allow(body(self.rec()))[0])

    def test_gate_without_contacts(self):
        with tempfile.TemporaryDirectory() as home:
            g = self.gate(home, None)
            self.assertEqual(g.load(), 0)
            self.assertEqual(g.allow(plistlib.dumps({"SenderRecordData": self.rec()})), (None, "not in contacts"))


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl command")
class ContactsReceiverTests(ReceiverHarness):
    """Receive from contacts only, over loopback TLS: a non-contact gets no name at /Discover and a 403 at /Ask."""

    def discover(self, c, body):
        self.post(c, "/Discover", body)
        c.settimeout(5)
        data = b""
        while b"\r\n\r\n" not in data:
            data += c.recv(4096)
        head, _, rest = data.partition(b"\r\n\r\n")
        n = int(re.search(rb"Content-Length: (\d+)", head).group(1))
        while len(rest) < n:
            rest += c.recv(4096)
        return int(head.split()[1]), plistlib.loads(rest[:n])

    def test_non_contact_is_not_answered(self):
        self.start()
        self.rx.gate = lambda body: (None, "not in contacts")
        status, d = self.discover(self.connect(), fx("macos27-discover-request.plist"))
        self.assertEqual((status, d), (200, {"StatusCode": 401}))
        c = self.connect()
        self.post(c, "/Ask", fx("macos27-ask-request.plist"))
        self.assertEqual(self.status(c), 403)
        self.assertEqual(self.d.state["pending_asks"], [])
        self.assertEqual(self.d.state["contacts_refused"], 1)                 # one sender, counted once

    def test_contact_is_answered_and_named(self):
        self.start()
        self.rx.gate = lambda body: ("Jane Doe", None)
        status, d = self.discover(self.connect(), fx("macos27-discover-request.plist"))
        self.assertEqual((status, d["ReceiverComputerName"]), (200, self.cfg["name"]))
        c, ask_id = self.ask()
        self.assertEqual(self.d.state["pending_asks"][0]["contact"], "Jane Doe")
        self.d.answer(ask_id, False)

    def test_receive_from_contacts_needs_contacts(self):
        self.start()
        with tempfile.TemporaryDirectory() as home:
            pw = mock.Mock(pw_dir=home, pw_uid=os.getuid())
            with mock.patch.object(daemon.Daemon, "owner", lambda d: pw):
                with self.assertRaisesRegex(ValueError, "no contacts imported"):
                    self.d.receive_on(10, "contacts")
                with self.assertRaisesRegex(ValueError, "everyone | contacts"):
                    self.d.receive_on(10, "friends")


class FakeNotification:
    """What notify-send -p -A gives the agent: the notification id on a line, an action line when it is answered."""

    def __init__(self, nid):
        r, w = os.pipe()
        self.stdout, self.w = os.fdopen(r, "r"), os.fdopen(w, "w")
        self.w.write(nid + "\n")
        self.w.flush()

    def answered(self, action=""):
        self.w.write(action + "\n")
        self.w.flush()
        self.w.close()

    def wait(self):
        pass


class AgentTests(unittest.TestCase):
    ASK = {"id": "Aabc", "sender": "iPhone", "files": [{"name": "a.txt", "size": 1}], "bytes": 1,
           "expires": time.time() + 60}

    def setUp(self):
        self.a = agent.Agent()
        self.dismissed, self.answers = [], []
        for patch in (mock.patch.object(agent.subprocess, "run", lambda cmd, **kw: self.dismissed.append(cmd)),
                      mock.patch.object(agent.cli, "call",
                                        lambda req, *a, **kw: self.answers.append(req) or {"ok": True})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_close_after_the_prompt_is_shown_dismisses_it_and_answers_nothing(self):
        note = FakeNotification("41")
        self.a.notify = lambda *args, **kw: note
        t = threading.Thread(target=self.a.on_ask, args=(self.ASK,), daemon=True)
        t.start()
        self.assertTrue(wait_for(lambda: self.a.notes.get("Aabc") == "41"))
        self.a.on_ask_closed("Aabc", "cancelled")
        self.assertEqual(self.dismissed, [["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications", "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.CloseNotification", "41"]])
        note.answered("")                               # mako closed it: notify-send exits without an action
        t.join(3)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.answers, [])              # no Decline sent for an ask that is already closed

    def test_close_before_the_notification_id_is_known(self):
        """ask_closed overtaking on_ask (the sender cancelled at once): the prompt is dismissed when it appears."""
        note = FakeNotification("42")
        self.a.notify = lambda *args, **kw: note
        self.a.on_ask_closed("Aabc", "cancelled")
        self.assertEqual(self.dismissed, [])
        t = threading.Thread(target=self.a.on_ask, args=(self.ASK,), daemon=True)
        t.start()
        t.join(3)
        self.assertFalse(t.is_alive())                  # did not wait for an answer to a closed ask
        self.assertEqual(self.dismissed, [["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications", "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.CloseNotification", "42"]])
        self.assertEqual((self.answers, self.a.notes, self.a.closed), ([], {}, set()))

    def test_click_answers_the_open_ask(self):
        note = FakeNotification("43")
        self.a.notify = lambda *args, **kw: note
        t = threading.Thread(target=self.a.on_ask, args=(self.ASK,), daemon=True)
        t.start()
        self.assertTrue(wait_for(lambda: self.a.notes.get("Aabc") == "43"))
        note.answered("default")
        t.join(3)
        self.assertEqual(self.answers, [{"cmd": "answer", "id": "Aabc", "accept": True}])
        self.assertEqual(self.dismissed, [])

    def test_mirroring_notification_stop_turns_airplay_off(self):
        """A sender starts mirroring: one persistent "is mirroring" note per sender and stream; its Stop turns AirPlay
        off; the note goes when the stream ends."""
        notes, shown = [FakeNotification("50"), FakeNotification("51")], []

        def notify(summary, body, actions=(), timeout=None, **kw):
            if actions:
                shown.append((body, actions, timeout))
                return notes[len(shown) - 1]
        self.a.notify = notify
        ev = {"event": "airplay_client", "client": {"name": "Studio", "model": "Mac14,14", "deviceid": "22:A8"}}
        self.a.on_airplay_client(ev)
        self.a.on_airplay_client(ev)                   # the same sender's next connection: no second note
        self.assertEqual(shown, [("“Studio” is mirroring to this Mac.", [("stop", "Stop")], 0)])
        self.assertTrue(wait_for(lambda: self.a.mirroring.get("22:A8", [None])[0] == "50"))
        notes[0].answered("stop")
        self.assertTrue(wait_for(lambda: self.answers == [{"cmd": "airplay", "on": False}]))
        self.a.airplay = "on"
        self.a.on_airplay_state({"mode": "on", "status": "streaming", "name": "m5pro Linux"})
        self.a.on_airplay_state({"mode": "off", "status": "off", "name": "m5pro Linux"})   # stream and receiver end
        self.assertIn("50", [c[-1] for c in self.dismissed])                               # the note was taken down
        self.a.on_airplay_client(ev)                   # a new stream: a new note
        self.assertEqual(len(shown), 2)
        notes[1].answered("")                          # dismissed: AirPlay stays on
        time.sleep(0.2)
        self.assertEqual(self.answers, [{"cmd": "airplay", "on": False}])

    def test_mirroring_note_of_a_connection_that_never_streamed_is_replaced(self):
        notes, shown = [FakeNotification("60"), FakeNotification("61")], []

        def notify(summary, body, actions=(), **kw):
            if actions:
                shown.append(body)
                return notes[len(shown) - 1]
        self.a.notify = notify
        ev = {"event": "airplay_client", "client": {"name": "Studio", "deviceid": "22:A8"}}
        self.a.on_airplay_state({"mode": "on", "status": "ready", "name": "m5pro Linux"})
        self.a.on_airplay_client(ev)                   # connected, dropped before it streamed
        self.assertTrue(wait_for(lambda: self.a.mirroring.get("22:A8", [None])[0] == "60"))
        self.a.mirroring["22:A8"][1] -= agent.AIRPLAY_CLIENT_SAME + 1
        self.a.on_airplay_client(ev)                   # a later stream: old note down, a new one up
        self.assertEqual(len(shown), 2)
        self.assertIn("60", [c[-1] for c in self.dismissed])
        for n in notes:
            n.answered("")

if __name__ == "__main__":
    unittest.main()
