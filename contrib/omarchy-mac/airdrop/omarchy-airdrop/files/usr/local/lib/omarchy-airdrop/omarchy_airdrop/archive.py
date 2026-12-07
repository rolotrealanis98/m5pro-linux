# SPDX-License-Identifier: MIT
"""AirDrop payload formats, streaming in both directions.

macOS 27 uploads `application/x-dvzip`: records of [be32 compressed length][zlib stream], or, with the length's top bit
set, [be32 0x80000000|length][the bytes as they are] for a piece zlib does not shrink (photos, videos, random data:
seen from the Studio with a 30 MB random file, airdrop-16); the records joined are an odc cpio archive ("070707"). Older senders (and OpenDrop) use `application/x-cpio`, a gzip-compressed cpio.
cpio entries are read in odc and newc form; we write odc, as macOS does.

Also runnable as a small tool, used by the daemon to touch user files only with the user's own rights:
  python3 -m omarchy_airdrop.archive extract DEST CONTENT_TYPE < body     prints {"saved": [...], "bytes": N}
  python3 -m omarchy_airdrop.archive scan PATH...                         prints the items as JSON
  python3 -m omarchy_airdrop.archive pack < scan.json                      writes the odc cpio to stdout, as
                                                                          [be32 length][piece] frames
"""
import json
import os
import stat
import struct
import sys
import time
import zlib

CHUNK = 1 << 16
# Largest cpio piece per dvzip record when sending. macOS 27's sharingd failed a 2 MB transfer sent in 1 MB records
# ("Decompression failed ... No such file or directory" at Accept) and took it in 64 KB records (airdrop-14).
RECORD = 1 << 16


class FormatError(ValueError):
    pass


# ---------------------------------------------------------------------------------------------------------- decoding

STORED = 0x80000000
MAX_RECORD_LEN = 16 << 20      # macOS writes records of at most 64 KB of payload; anything near this is not dvzip


class DvzipDecoder:
    """Feed raw dvzip bytes, get the inflated payload back. A zero length record ends the stream; a length with the
    top bit set is a stored record (its bytes are payload as they are)."""

    def __init__(self):
        self.buf = b""
        self.left = 0
        self.z = None             # None while inside a stored record
        self.done = False
        self.records = 0

    def feed(self, data):
        out = []
        self.buf += data
        while self.buf and not self.done:
            if self.left == 0:
                if len(self.buf) < 4:
                    break
                n = struct.unpack(">I", self.buf[:4])[0]
                self.buf = self.buf[4:]
                if n == 0:
                    self.done = True
                    break
                self.records += 1
                stored, n = bool(n & STORED), n & ~STORED
                if n == 0 or n > MAX_RECORD_LEN:
                    raise FormatError(f"dvzip record {self.records}: bad length {n}")
                self.left, self.z = n, (None if stored else zlib.decompressobj())
            take, self.buf = self.buf[:self.left], self.buf[self.left:]
            self.left -= len(take)
            if self.z is None:
                out.append(take)
                continue
            try:
                out.append(self.z.decompress(take))
                if self.left == 0:
                    out.append(self.z.flush())
                    if not self.z.eof:
                        raise FormatError("dvzip record ends inside its zlib stream")
            except zlib.error as e:
                raise FormatError(f"dvzip record {self.records}: {e}") from None
        return b"".join(out)

    @property
    def at_record_end(self):
        """No record is half-read (everything fed so far ends on a record boundary)."""
        return self.left == 0

    def close(self):
        if self.left or (self.buf and not self.done):
            raise FormatError("dvzip stream truncated")
        return b""


class GzipDecoder:
    """gzip or zlib (auto-detected), several members allowed."""

    at_record_end = True            # no records: the cpio trailer alone ends the archive

    def __init__(self):
        self.z = zlib.decompressobj(47)

    def feed(self, data):
        out = []
        while data:
            try:
                out.append(self.z.decompress(data))
            except zlib.error as e:
                raise FormatError(f"gzip: {e}") from None
            if self.z.eof:
                data = self.z.unused_data
                self.z = zlib.decompressobj(47)
                if data.strip(b"\0") == b"":
                    data = b""
            else:
                data = b""
        return b"".join(out)

    def close(self):
        return self.z.flush()


class Identity:
    at_record_end = True

    def feed(self, data):
        return data

    def close(self):
        return b""


def decoder_for(content_type):
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct == "application/x-dvzip":
        return DvzipDecoder()
    if ct in ("application/x-cpio", "application/gzip", "application/x-gzip"):
        return GzipDecoder()
    if ct in ("application/x-cpio-raw", "application/octet-stream", ""):
        return Identity()
    raise FormatError(f"unsupported upload type {content_type!r}")


def safe_relpath(name):
    """An archive member name as a relative path that stays inside the destination, or None to skip it."""
    parts = []
    for p in name.replace("\\", "/").split("/"):
        if p in ("", "."):
            continue
        if p == ".." or "\0" in p:
            return None
        parts.append(p)
    return "/".join(parts) or None


def is_appledouble(rel):
    """True for macOS AppleDouble metadata members (iOS sends "._IMG_0090.JPG" next to the photo)."""
    parts = rel.split("/")
    return parts[-1].startswith("._") or "__MACOSX" in parts


class CpioExtractor:
    """Streaming cpio (odc / newc) reader that writes regular files and directories below DEST.

    Symlinks, devices and anything else are skipped. Names are confined to DEST. Modes keep only the exec bits.
    """

    def __init__(self, dest):
        self.dest = os.path.realpath(dest)
        self.buf = b""
        self.state = "header"
        self.cur = None          # (fileobj or None, bytes left, pad after)
        self.done = False
        self.files = []          # relative paths written
        self.top = []            # top-level names, in archive order
        self.bytes = 0
        self.skipped = []

    def _target(self, rel):
        path = os.path.realpath(os.path.join(self.dest, rel))
        if path != self.dest and not path.startswith(self.dest + os.sep):
            return None
        return path

    def _note_top(self, rel):
        top = rel.split("/")[0]
        if top not in self.top:
            self.top.append(top)

    def _header(self):
        """Parse one header + name from self.buf; return False if more bytes are needed."""
        if len(self.buf) < 6:
            return False
        magic = self.buf[:6]
        if magic == b"070707":
            if len(self.buf) < 76:
                return False
            h = self.buf[:76]
            try:
                mode = int(h[18:24], 8)
                mtime = int(h[48:59], 8)
                namesize = int(h[59:65], 8)
                filesize = int(h[65:76], 8)
            except ValueError:
                raise FormatError("bad odc header") from None
            hlen, npad, dpad = 76, 0, 0
        elif magic in (b"070701", b"070702"):
            if len(self.buf) < 110:
                return False
            h = self.buf[:110]
            try:
                f = [int(h[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
            except ValueError:
                raise FormatError("bad newc header") from None
            mode, mtime, filesize, namesize = f[1], f[5], f[6], f[11]
            hlen = 110
            npad = (-(hlen + namesize)) % 4
            dpad = (-filesize) % 4
        else:
            if self.buf.strip(b"\0") == b"":
                self.buf = b""
                return False
            raise FormatError(f"not a cpio header: {magic!r}")
        if len(self.buf) < hlen + namesize + npad:
            return False
        name = self.buf[hlen:hlen + namesize].rstrip(b"\0").decode("utf-8", "replace")
        self.buf = self.buf[hlen + namesize + npad:]
        if name == "TRAILER!!!":
            self.done = True
            self.buf = b""
            return True
        rel = safe_relpath(name)
        if rel and is_appledouble(rel):
            rel = None           # macOS metadata ("._name", __MACOSX): not a user file
        fobj = None
        kind = stat.S_IFMT(mode)
        target = self._target(rel) if rel else None
        if rel is None or target is None:
            if name not in (".", "./"):
                self.skipped.append(name)
        elif kind == stat.S_IFDIR:
            os.makedirs(target, exist_ok=True)
            self._note_top(rel)
        elif kind == stat.S_IFREG:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            fobj = open(target, "wb")
            os.fchmod(fobj.fileno(), 0o755 if mode & 0o111 else 0o644)
            self.files.append(rel)
            self._note_top(rel)
        else:
            self.skipped.append(name)
        self.cur = [fobj, filesize, dpad, target, mtime]
        self.state = "data"
        return True

    def feed(self, data):
        self.buf += data
        while not self.done:
            if self.state == "header":
                if not self._header():
                    return
                continue
            fobj, left, pad, target, mtime = self.cur
            if left:
                take = self.buf[:left]
                if not take:
                    return
                self.buf = self.buf[len(take):]
                if fobj:
                    fobj.write(take)
                    self.bytes += len(take)
                self.cur[1] = left - len(take)
                continue
            if len(self.buf) < pad:
                return
            self.buf = self.buf[pad:]
            if fobj:
                fobj.close()
                try:
                    os.utime(target, (mtime, mtime))
                except OSError:
                    pass
            self.cur = None
            self.state = "header"

    def close(self):
        if self.cur and self.cur[0]:
            self.cur[0].close()
        if not self.done:
            raise FormatError("cpio archive truncated (no trailer)")


def extract_stream(chunks, content_type, dest):
    """Decode and extract an iterable of body chunks into DEST. Returns the CpioExtractor as soon as the archive is
    complete: the cpio trailer is in (so every entry before it was written in full, at the size its header gives) and
    so is the rest of the dvzip record holding it. What may follow (a zero-length record, the chunked body's
    terminator, the connection's end) is not waited for: macOS 27 often never sends the terminator (airdrop-18).
    If the input ends after the trailer but inside its record (the end of the stream lost, airdrop-14), the archive
    still counts."""
    dec = decoder_for(content_type)
    ex = CpioExtractor(dest)
    for c in chunks:
        out = dec.feed(c)
        if out and not ex.done:
            ex.feed(out)
        if ex.done and dec.at_record_end:
            return ex
    if ex.done:
        return ex
    tail = dec.close()
    if tail:
        ex.feed(tail)
    ex.close()
    return ex


def unique_name(folder, name):
    """name, or "stem (1).ext", "stem (2).ext" ... whichever does not exist in folder yet."""
    stem, ext = os.path.splitext(name)
    if name.startswith(".") and not ext:
        stem, ext = name, ""
    cand, n = name, 0
    while os.path.lexists(os.path.join(folder, cand)):
        n += 1
        cand = f"{stem} ({n}){ext}"
    return cand


def extract_to_downloads(chunks, content_type, downloads, tag):
    """Extract into a hidden staging folder in DOWNLOADS, then move each top-level item next to it with a free name.
    Returns (list of final paths, payload bytes)."""
    os.makedirs(downloads, exist_ok=True)
    stage = os.path.join(downloads, f".omarchy-airdrop-{tag}")
    os.makedirs(stage, exist_ok=False)
    saved = []
    try:
        ex = extract_stream(chunks, content_type, stage)
        for top in ex.top:
            final = unique_name(downloads, top)
            os.rename(os.path.join(stage, top), os.path.join(downloads, final))
            saved.append(os.path.join(downloads, final))
        return saved, ex.bytes
    finally:
        _rmtree(stage)


def _rmtree(path):
    for root, dirs, files in os.walk(path, topdown=False):
        for f in files:
            os.unlink(os.path.join(root, f))
        for d in dirs:
            p = os.path.join(root, d)
            os.unlink(p) if os.path.islink(p) else os.rmdir(p)
    if os.path.isdir(path):
        os.rmdir(path)


# ---------------------------------------------------------------------------------------------------------- encoding

UTI = {
    ".txt": "public.plain-text", ".md": "public.plain-text", ".log": "public.plain-text",
    ".jpg": "public.jpeg", ".jpeg": "public.jpeg", ".png": "public.png", ".heic": "public.heic",
    ".gif": "com.compuserve.gif", ".webp": "org.webmproject.webp", ".pdf": "com.adobe.pdf",
    ".mp4": "public.mpeg-4", ".m4v": "public.mpeg-4", ".mov": "com.apple.quicktime-movie",
    ".mp3": "public.mp3", ".m4a": "public.mpeg-4-audio", ".wav": "com.microsoft.waveform-audio",
    ".zip": "public.zip-archive", ".html": "public.html", ".json": "public.json", ".csv": "public.comma-separated-values-text",
}


def uti_for(name, is_dir=False):
    if is_dir:
        return "public.folder"
    return UTI.get(os.path.splitext(name)[1].lower(), "public.data")


def scan(paths):
    """The items to send: top-level entries (for the /Ask) and every member (for the archive), sizes included."""
    tops, members, total = [], [], 0
    for p in paths:
        p = os.path.abspath(p)
        base = os.path.basename(p.rstrip("/"))
        st = os.stat(p)
        if stat.S_ISDIR(st.st_mode):
            size = 0
            members.append({"name": base, "path": p, "dir": True, "size": 0, "mode": 0o40755, "mtime": int(st.st_mtime)})
            for root, dirs, files in os.walk(p):
                dirs.sort()
                rel_root = os.path.join(base, os.path.relpath(root, p)) if root != p else base
                for d in dirs:
                    dp = os.path.join(root, d)
                    if os.path.islink(dp):
                        continue
                    members.append({"name": os.path.join(rel_root, d), "path": dp, "dir": True, "size": 0,
                                    "mode": 0o40755, "mtime": int(os.stat(dp).st_mtime)})
                for f in sorted(files):
                    fp = os.path.join(root, f)
                    fst = os.stat(fp)
                    if not stat.S_ISREG(fst.st_mode):
                        continue
                    members.append({"name": os.path.join(rel_root, f), "path": fp, "dir": False, "size": fst.st_size,
                                    "mode": 0o100755 if fst.st_mode & 0o111 else 0o100644, "mtime": int(fst.st_mtime)})
                    size += fst.st_size
            tops.append({"name": base, "dir": True, "size": size, "type": uti_for(base, True)})
        elif stat.S_ISREG(st.st_mode):
            members.append({"name": base, "path": p, "dir": False, "size": st.st_size,
                            "mode": 0o100755 if st.st_mode & 0o111 else 0o100644, "mtime": int(st.st_mtime)})
            tops.append({"name": base, "dir": False, "size": st.st_size, "type": uti_for(base)})
            size = st.st_size
        else:
            raise FormatError(f"{p}: not a regular file or folder")
        total += size
    names = [t["name"] for t in tops]
    if len(set(names)) != len(names):
        raise FormatError("two items with the same name")
    return {"items": tops, "members": members, "bytes": total, "cpio_bytes": cpio_size(members)}


def _odc_header(name, mode, size, mtime, ino):
    nb = name.encode() + b"\0"
    return ("070707%06o%06o%06o%06o%06o%06o%06o%011o%06o%011o" % (
        0, ino, mode, 0, 0, 1, 0, mtime, len(nb), size)).encode() + nb


def cpio_size(members):
    n = 76 + 2                      # the "." entry
    for m in members:
        n += 76 + len(("./" + m["name"]).encode()) + 1 + (0 if m["dir"] else m["size"])
    n += 76 + len(b"TRAILER!!!\0")
    return n + (-n) % 512


def cpio_stream(members, opener=open):
    """Yield an odc cpio archive of MEMBERS (as from scan), one chunk per entry (header and data together), files over
    64 KB in several chunks: macOS 27 puts each chunk in its own dvzip record, and so do we. A file that changed size
    since the scan is cut or zero-padded to the scanned size, so the archive matches what the /Ask announced."""
    # macOS's archives start with a "." directory entry; sharingd's extraction fails (ENOENT) without it
    root = _odc_header(".", 0o40755, 0, int(time.time()), 0)
    n = len(root)
    yield root
    for ino, m in enumerate(members, 1):
        size = 0 if m["dir"] else m["size"]
        piece = _odc_header("./" + m["name"], m["mode"], size, m["mtime"], ino)
        if not m["dir"]:
            left = size
            with opener(m["path"], "rb") as f:
                while left:
                    want = min(RECORD - len(piece), left)
                    b = f.read(want) or b"\0" * want
                    left -= len(b)
                    piece += b
                    if len(piece) >= RECORD and left:
                        n += len(piece)
                        yield piece
                        piece = b""
        n += len(piece)
        yield piece
    t = _odc_header("TRAILER!!!", 0, 0, 0, 0)
    n += len(t)
    yield t + b"\0" * ((-n) % 512)


SAMPLE = 4096        # bytes from the middle of a record that deflate() tries at zlib's fastest level
INCOMPRESSIBLE = 0.9    # a sample that stays above this share of its size is not worth compressing
WORKERS = min(4, os.cpu_count() or 1)       # records compressed at once when sending


def deflate(data, level=6):
    """DATA as one zlib stream. A record that will not shrink (photos, videos, archives, random data: most of what is
    sent) costs as much to compress at level 6 as text does, about 70 MB/s against 40 on one core of a Mac Studio, and
    gains nothing: when a sample from its middle stays above INCOMPRESSIBLE at level 1, the record is wrapped as it is,
    at level 0 (stored blocks, 100 times faster; still a zlib stream, as every record is)."""
    if len(data) >= 4 * SAMPLE:
        mid = len(data) // 2
        sample = data[mid - SAMPLE // 2:mid + SAMPLE // 2]
        if len(zlib.compress(sample, 1)) > INCOMPRESSIBLE * SAMPLE:
            level = 0
    return zlib.compress(data, level)


class DvzipEncoder:
    """Collect payload bytes into records of RECORD bytes; each record is its own zlib stream."""

    def __init__(self, record=1 << 20, level=6):
        self.record, self.level, self.buf = record, level, b""

    def _rec(self, data):
        z = deflate(data, self.level)
        return struct.pack(">I", len(z)) + z

    def feed(self, data):
        self.buf += data
        out = []
        while len(self.buf) >= self.record:
            out.append(self._rec(self.buf[:self.record]))
            self.buf = self.buf[self.record:]
        return b"".join(out)

    def close(self):
        out = self._rec(self.buf) if self.buf else b""
        self.buf = b""
        return out

    def frame(self, data):
        """DATA as a record of its own (after whatever feed() left pending)."""
        return self.close() + (self._rec(data) if data else b"")

    def records(self, chunks, workers=WORKERS):
        """Yield (payload bytes, record) for each of CHUNKS, in order, each chunk as a record of its own (as frame()).
        WORKERS records are compressed at once: zlib lets go of the interpreter lock, so one core no longer sets the
        speed of a send. Reading the next chunk and writing the last record go on meanwhile."""
        if workers <= 1:
            for c in chunks:
                yield len(c), self.frame(c)
            return
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        pending = deque()
        with ThreadPoolExecutor(workers, "dvzip") as pool:
            for c in chunks:
                pending.append((len(c), pool.submit(self._rec, c) if c else None))
                if len(pending) >= 2 * workers:
                    n, f = pending.popleft()
                    yield n, f.result() if f else b""
            while pending:
                n, f = pending.popleft()
                yield n, f.result() if f else b""


class GzipEncoder:
    def __init__(self, level=6):
        self.z = zlib.compressobj(level, zlib.DEFLATED, 31)

    def feed(self, data):
        return self.z.compress(data)

    def close(self):
        return self.z.flush()

    def frame(self, data):
        return self.z.compress(data)

    def records(self, chunks, workers=1):
        for c in chunks:
            yield len(c), self.frame(c)


def encoder_for(fmt, record=1 << 20):
    if fmt == "dvzip":
        return DvzipEncoder(record), "application/x-dvzip"
    if fmt == "cpio":
        return GzipEncoder(), "application/x-cpio"
    raise FormatError(f"unknown send format {fmt}")


# ---------------------------------------------------------------------------------------------------------- tool

def _main(argv):
    if not argv:
        sys.exit(__doc__)
    op = argv[0]
    if op == "extract":
        dest, ctype = argv[1], argv[2]
        tag = argv[3] if len(argv) > 3 else f"{int(time.time())}-{os.getpid()}"

        def chunks():
            while True:
                b = sys.stdin.buffer.read1(CHUNK) if hasattr(sys.stdin.buffer, "read1") else sys.stdin.buffer.read(CHUNK)
                if not b:
                    return
                yield b
        try:
            saved, n = extract_to_downloads(chunks(), ctype, dest, tag)
        except (FormatError, OSError) as e:
            print(json.dumps({"error": str(e)}))
            return 1
        print(json.dumps({"saved": saved, "bytes": n}))
        return 0
    if op == "scan":
        try:
            print(json.dumps(scan(argv[1:])))
        except (FormatError, OSError) as e:
            print(json.dumps({"error": str(e)}))
            return 1
        return 0
    if op == "pack":
        # members come as JSON on stdin (from scan), so the archive matches the /Ask exactly
        members = json.load(sys.stdin)["members"]
        out = sys.stdout.buffer
        for c in cpio_stream(members):       # framed: [be32 length][piece], so record boundaries survive the pipe
            out.write(struct.pack(">I", len(c)) + c)
        out.flush()
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
