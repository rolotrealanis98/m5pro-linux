#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Loopback throughput benchmark for omarchy-airdrop (airdrop-19): is the userspace the bottleneck once the radio is fast?

  python3 tests/bench_loopback.py [--mb 256] [--scratch DIR] [--kinds text,random,mixed,many] [--quick] [--out FILE]
                                  [--stages receive,send,parts,paced,variants]

Everything runs over 127.0.0.1 / ::1, with the service's own code: the receive path is a real Receiver (TLS, SockReader,
chunked parsing, the extractor child process, the daemon's progress/state hooks) fed by a separate client process that
writes a dvzip body as macOS 27 frames it; the send path is the real sender.send() (cpio packer child, dvzip encoder,
chunked TLS write) into a draining sink process. The stages in between are timed on their own to show which one limits.

MB/s is 1e6 bytes per second. "payload" is the cpio archive (uncompressed), "wire" what goes through TLS (compressed
dvzip records plus chunk framing). The radio carries wire bytes, so wire MB/s is the number to compare with the link.
cpu% is CPU seconds over wall seconds of that process: a process near 100% is the one that limits.

Needs the openssl command (the daemon makes its certificate with it) and a scratch directory with room for a few times
--mb (it is TMPDIR when not given; the temporary folders are removed at the end).
"""
import argparse
import json
import os
import pwd
import random
import resource
import select
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(HERE, "..", "files", "usr", "local", "lib", "omarchy-airdrop")
sys.path.insert(0, LIB)

from omarchy_airdrop import archive, config, daemon, proto, receiver, sender  # noqa: E402

IFACE = "lo0" if sys.platform == "darwin" else "lo"
MB = 1e6
CASES = {"text": "compressible text, one file", "random": "incompressible random data, one file",
         "mixed": "a folder: text and random files of 1 KB to 8 MB, and empty ones",
         "many": "a folder of small files, 1 to 64 KB, half text, half random (at most 64 MB)"}


# ------------------------------------------------------------------------------------------------------ test data

TEXT = None


def text_block(n=4 << 20, seed=1):
    """About N bytes of English-like text: random words, common ones more often (zlib shrinks it about 3x at level 6, as
    it does a log or a document)."""
    rnd = random.Random(seed)
    letters = "etaoinshrdlucmfwypvbgkjqxz"
    words = ["".join(rnd.choices(letters, weights=range(26, 0, -1), k=rnd.randint(2, 9))) for _ in range(6000)]
    weights = [1 / (i + 1) for i in range(len(words))]
    out, size = [], 0
    while size < n:
        line = " ".join(rnd.choices(words, weights, k=rnd.randint(6, 16))) + "\n"
        out.append(line)
        size += len(line)
    return "".join(out).encode()[:n]


def write_file(path, kind, size, seed):
    """A file of SIZE bytes: random, or text (a 4 MB block cut at a different place for each file and repeated: zlib's
    window is 32 KB, so the repeat does not help it)."""
    global TEXT
    with open(path, "wb") as f:
        if kind == "random":
            left = size
            while left:
                n = min(left, 8 << 20)
                f.write(os.urandom(n))
                left -= n
        else:
            if TEXT is None:
                TEXT = text_block()
            start, left = (seed * 7919) % len(TEXT), size
            while left:
                part = TEXT[start:start + left]
                f.write(part)
                left -= len(part)
                start = 0


def make_corpus(root, case, mb):
    """Returns archive.scan() of the case's files below ROOT."""
    total = int(mb * MB)
    if case in ("text", "random"):
        p = os.path.join(root, f"{case}.bin" if case == "random" else f"{case}.txt")
        write_file(p, case, total, 1)
        return archive.scan([p])
    folder = os.path.join(root, case)
    os.makedirs(os.path.join(folder, "sub"))
    rnd, i = random.Random(7), 0
    sizes = [0, 1, 1000, 65535, 65536, 65537, 100000] if case == "mixed" else []
    if case == "many":
        total = min(total, int(64 * MB))
    left = total
    while left > 0:
        i += 1
        if case == "many":
            size = min(left, rnd.randint(1000, 64000))
        else:
            size = min(left, sizes.pop(0) if sizes else int(rnd.lognormvariate(12, 1.6)) + 1, 8 << 20)
        kind = "random" if i % 2 else "text"
        d = folder if i % 3 else os.path.join(folder, "sub")
        write_file(os.path.join(d, f"f{i:04d}.{'bin' if kind == 'random' else 'txt'}"), kind, size, i)
        left -= size
    return archive.scan([folder])


def macos_records(pieces, record, level=6):
    """The cpio PIECES as dvzip records, as sharingd writes them: one record per piece (RECORD 0) or per RECORD payload
    bytes, each a zlib stream, or stored (top bit) when zlib does not shrink it. Compressed on all cores."""
    if record:
        pieces = list(rebatch(pieces, record))

    def one(piece):
        z = zlib.compress(piece, level)
        if len(z) >= len(piece):
            return struct.pack(">I", archive.STORED | len(piece)) + piece
        return struct.pack(">I", len(z)) + z
    with ThreadPoolExecutor(os.cpu_count()) as ex:
        return list(ex.map(one, pieces, chunksize=16))


def rebatch(pieces, record):
    buf = bytearray()
    for p in pieces:
        buf += p
        while len(buf) >= record:
            yield bytes(buf[:record])
            del buf[:record]
    if buf:
        yield bytes(buf)


def http_chunks(body, plan):
    """BODY as chunked frames, in writes of about 128 KiB. PLAN "macos": the chunk sizes the Studio's sharingd produced
    (airdrop-18: 131058, 13 and 1 byte for each 128 KiB written, the rest in one or two chunks); else a fixed size.
    No terminator (macOS 27 often sends none)."""
    sizes, left = [], len(body)
    if plan == "macos":
        while left > 131072:
            sizes += [131058, 13, 1]
            left -= 131072
        if left > 67625:
            sizes += [67625, left - 67625]
        elif left:
            sizes.append(left)
    else:
        n = int(plan)
        sizes = [n] * (left // n) + ([left % n] if left % n else [])
    out, pos, group = [], 0, []
    for n in sizes:
        group.append(b"%X\r\n" % n + body[pos:pos + n] + b"\r\n")
        pos += n
        if sum(map(len, group)) >= 131072:
            out.append(b"".join(group))
            group = []
    if group:
        out.append(b"".join(group))
    return out


# ------------------------------------------------------------------------------------------------------ processes

def cpu():
    return time.process_time()


def children_cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime


def role_client(a):
    """Plays the sender: a body file over TLS (or plain TCP) to the server. Prints {"secs", "cpu", "status"}."""
    with open(a.file, "rb") as f:
        frames = []
        while True:
            h = f.read(8)
            if not h:
                break
            frames.append(f.read(struct.unpack(">Q", h)[0]))
    ctx = sender._ctx()

    def connect():
        s = socket.create_connection(("::1", a.port), timeout=120)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s if a.mode == "tcp" else ctx.wrap_socket(s)

    def post(s, path, body=b"", **hdr):
        h = [f"POST {path} HTTP/1.1", "Host: bench", "Content-Type: application/x-dvzip" if "TransferID" in hdr else
             "Content-Type: application/octet-stream", "Connection: keep-alive"]
        h += [f"{k}: {v}" for k, v in hdr.items()]
        h.append(f"Content-Length: {len(body)}" if not hdr.get("chunked") else "Transfer-Encoding: chunked")
        s.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body)

    def status(s):
        data = b""
        while b"\r\n\r\n" not in data:
            b = s.recv(4096)
            if not b:
                break
            data += b
        return int(data.split()[1]) if data.startswith(b"HTTP/1.1") else None

    out = {}
    if a.mode == "upload":
        tid = "E607E079-C3F5-49A9-8564-E4A8AF22BA4E"
        ask = connect()
        post(ask, "/Ask", proto.ask_request(tid, "bench", "MacBookPro", "bench", json.loads(a.items)))
        up = connect()
        hdr = f"POST /Upload HTTP/1.1\r\nUser-Agent: AirDrop/1.0\r\nTotalBytes: {a.total}\r\n"
        hdr += f"Content-Type: application/x-dvzip\r\nTransferID: {tid}\r\nConnection: keep-alive\r\n"
        hdr += "Transfer-Encoding: chunked\r\n\r\n"
        up.sendall(hdr.encode())
        ask_status = []
        threading.Thread(target=lambda: ask_status.append(status(ask)), daemon=True).start()
        c0, t0 = cpu(), time.perf_counter()
        sent = 0
        for fr in frames:
            if a.pace:          # at A.PACE MB/s on the wire, in writes of 16 KB: what a link of that speed delivers
                for i in range(0, len(fr), 1 << 14):
                    up.sendall(fr[i:i + (1 << 14)])
                    sent += min(1 << 14, len(fr) - i)
                    wait = t0 + sent / (a.pace * 1e6) - time.perf_counter()
                    if wait > 0.0005:
                        time.sleep(wait)
            else:
                up.sendall(fr)
        out["status"] = status(up)
        out["secs"] = time.perf_counter() - t0
        out["cpu"] = cpu() - c0
        out["ask"] = ask_status[0] if ask_status else None
    else:
        s = connect()
        c0, t0 = cpu(), time.perf_counter()
        for fr in frames:
            s.sendall(fr)
        s.shutdown(socket.SHUT_WR)
        s.settimeout(120)
        try:
            while s.recv(1 << 16):          # until the server closes: TLS 1.3 tickets are unread, and exiting would reset
                pass
        except (OSError, ssl.SSLError):
            pass
        out["secs"], out["cpu"] = time.perf_counter() - t0, cpu() - c0
    print(json.dumps(out), flush=True)


def role_sink(a):
    """Plays the receiver for the send benchmark: answers /Ask at once, drains the chunked /Upload with big reads and
    answers 200 at its terminator. Prints its port, then one JSON line per upload {"bytes", "secs", "cpu"}."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(a.cert, a.key)
    srv = socket.create_server(("::1", 0), family=socket.AF_INET6)
    print(srv.getsockname()[1], flush=True)

    def serve(raw):
        s = ctx.wrap_socket(raw, server_side=True)
        buf = bytearray(1 << 20)
        view = memoryview(buf)
        try:
            while True:
                head = b""
                while b"\r\n\r\n" not in head:
                    n = s.recv_into(buf)
                    if not n:
                        return
                    head += bytes(view[:n])
                head, _, rest = head.partition(b"\r\n\r\n")
                lines = head.decode("latin-1").split("\r\n")
                hdr = {k.strip().lower(): v.strip() for k, _, v in (x.partition(":") for x in lines[1:])}
                if "content-length" in hdr:
                    need = int(hdr["content-length"]) - len(rest)
                    while need > 0:
                        need -= s.recv_into(buf, min(need, len(buf)))
                    s.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                    continue
                # chunked: size lines are parsed, the data only counted
                t0, c0, total, left, state, line = time.perf_counter(), cpu(), 0, 0, "size", b""
                data, end = rest, len(rest)
                while True:
                    i = 0
                    while i < end:
                        if state == "data":
                            k = min(left, end - i)
                            i += k
                            left -= k
                            total += k
                            if not left:
                                state = "crlf"
                                line = b""
                        else:
                            j = data.find(b"\n", i, end)
                            if j < 0:
                                line += bytes(data[i:end])
                                break
                            line += bytes(data[i:j + 1])
                            i = j + 1
                            if state == "crlf":
                                state = "size"
                            else:
                                left = int(line.split(b";")[0].strip() or b"0", 16)
                                if left == 0:
                                    state = "end"
                                    break
                                state = "data"
                            line = b""
                    if state == "end":
                        break
                    n = s.recv_into(buf)
                    if not n:
                        return
                    data, end = buf, n
                s.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                print(json.dumps({"bytes": total, "secs": time.perf_counter() - t0, "cpu": cpu() - c0}), flush=True)
        except (OSError, ssl.SSLError):
            pass
        finally:
            raw.close()

    while True:
        c, _ = srv.accept()
        threading.Thread(target=serve, args=(c,), daemon=True).start()


def spawn(*args):
    return subprocess.Popen([sys.executable, os.path.abspath(__file__), *map(str, args)], stdout=subprocess.PIPE, text=True)


# ------------------------------------------------------------------------------------------------------ the server

class BenchDaemon(daemon.Daemon):
    """The real daemon's receive hooks (state file, events), accepting every ask at once, owned by the current user."""

    pw = None

    def owner(self):
        return self.pw

    def ask(self, slot):
        super().ask(slot)
        threading.Thread(target=self.rx.answer, args=(slot.id, True), daemon=True).start()

    def received(self, slot, saved, nbytes, error):
        super().received(slot, saved, nbytes, error)
        self.result = (saved, nbytes, error)


def setup_paths(scratch):
    """The daemon's run and state folders below SCRATCH, as the tests do; returns the TLS certificate and key."""
    run, state = os.path.join(scratch, "run"), os.path.join(scratch, "state")
    os.makedirs(run)
    for k, v in (("RUN_DIR", run), ("STATE_DIR", state), ("STATE_FILE", os.path.join(run, "state.json")),
                 ("SOCKET", os.path.join(run, "control.sock"))):
        mock.patch.object(config, k, v).start()
    return config.tls_files()


class Server:
    """A Receiver on ::1 as the tests build it (a listener of our own: no AWDL interface, no root), owned by the
    current user with a home folder below ROOT."""

    def __init__(self, root):
        self.home = os.path.join(root, "home")
        os.makedirs(os.path.join(self.home, "Downloads"), exist_ok=True)
        cfg = config.load(os.path.join(root, "no-such.conf"))
        cfg["ask_timeout"] = "60"
        self.d = BenchDaemon(cfg)
        self.d.pw = pwd.struct_passwd(("bench", "x", os.getuid(), os.getgid(), "", self.home, "/bin/sh"))
        self.d.result = None
        self.rx = self.d.rx = receiver.Receiver(cfg, "lo", 0, self.d.cert, self.d.key, self.d)
        self.rx.running = True
        self.listener = socket.create_server(("::1", 0), family=socket.AF_INET6)
        self.port = self.listener.getsockname()[1]
        self.threads = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                c, addr = self.listener.accept()
            except OSError:
                return
            self.rx.conns.acquire()
            t = threading.Thread(target=self.rx._serve, args=(c, addr), daemon=True)
            t.start()
            self.threads.append(t)

    def close(self):
        self.rx.stop()
        self.listener.close()
        for t in self.threads:
            t.join(10)


# ------------------------------------------------------------------------------------------------------ measurements

class Report:
    def __init__(self):
        self.rows = []
        self.lines = []

    def say(self, s=""):
        print(s, flush=True)
        self.lines.append(s)

    def row(self, case, stage, secs, payload=None, wire=None, cpus=None, note=""):
        """One result line: MB/s of payload and of wire bytes, the CPU use of the processes involved (name -> CPU s)."""
        p = f"{payload / MB / secs:8.1f}" if payload else "       -"
        w = f"{wire / MB / secs:8.1f}" if wire else "       -"
        c = "  ".join(f"{k} {v / secs * 100:3.0f}%" for k, v in (cpus or {}).items())
        self.say(f"{case:<8} {stage:<34} {p} {w}   {secs:7.2f}s  {c}{('  ' + note) if note else ''}")
        self.rows.append({"case": case, "stage": stage, "secs": secs, "payload_mbs": payload / MB / secs if payload else None,
                          "wire_mbs": wire / MB / secs if wire else None, "cpu": cpus or {}})

    def head(self, title):
        self.say()
        self.say(f"{title}")
        self.say(f"{'case':<8} {'stage':<34} {'payl MB/s':>8} {'wire MB/s':>8}   {'time':>8}  cpu")


def feeder_file(root, frames):
    path = os.path.join(root, "frames.bin")
    with open(path, "wb") as f:
        for fr in frames:
            f.write(struct.pack(">Q", len(fr)))
            f.write(fr)
    return path


def best_of(n, fn):
    """Seconds of the quickest of N runs of FN (the machine and its disk are shared: the quickest is the least disturbed)."""
    best = None
    for _ in range(n):
        t = time.perf_counter()
        fn()
        best = min(best or 1e9, time.perf_counter() - t)
    return best


def stage_isolated(rep, case, root, body, frames, cpio, scan, args):
    """Each stage of the receive path alone, in this process, on data in memory (files written to the scratch folder)."""
    wire = len(body)
    plain = len(cpio)
    n = args.parts_repeat

    off, recs = 0, []
    while off < len(body):
        k = struct.unpack(">I", body[off:off + 4])[0]
        recs.append((bool(k & archive.STORED), body[off + 4:off + 4 + (k & ~archive.STORED)]))
        off += 4 + (k & ~archive.STORED)
    rep.row(case, "zlib inflate (record by record)", best_of(n, lambda: [zlib.decompress(r) if not st else r for st, r in recs]),
            plain, wire)

    def decode(feed):
        dec = archive.DvzipDecoder()
        for i in range(0, len(body), feed):
            dec.feed(body[i:i + feed])
    for feed in (1 << 14, 1 << 16, 1 << 18):
        rep.row(case, f"DvzipDecoder.feed ({feed >> 10} KB feeds)", best_of(n, lambda: decode(feed)), plain, wire)

    def cpio_write(feed):
        dest = os.path.join(root, "cpio")
        os.makedirs(dest)
        ex = archive.CpioExtractor(dest)
        for i in range(0, len(cpio), feed):
            ex.feed(cpio[i:i + feed])
        ex.close()
        archive._rmtree(dest)
    for feed in (1 << 14, 1 << 16, 1 << 18):
        rep.row(case, f"CpioExtractor.feed ({feed >> 10} KB feeds, write)", best_of(n, lambda: cpio_write(feed)), plain, wire)

    def extract(feed):
        dest = os.path.join(root, "ext")
        os.makedirs(dest)
        archive.extract_stream((body[i:i + feed] for i in range(0, len(body), feed)), "application/x-dvzip", dest)
        archive._rmtree(dest)
    for feed in (1 << 14, 1 << 16):
        rep.row(case, f"extract_stream ({feed >> 10} KB reads, write)", best_of(n, lambda: extract(feed)), plain, wire)


def stage_tls_read(rep, case, root, frames, wire, plain):
    """The parent's side of the receive path without the extractor: bytes in over loopback, read the way the receiver
    reads them (SockReader + read_chunked), against plain sockets and bare recv() loops."""
    path = feeder_file(root, frames)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(*config.tls_files())
    lst = socket.create_server(("::1", 0), family=socket.AF_INET6)
    port = lst.getsockname()[1]
    devnull = os.open(os.devnull, os.O_RDONLY)

    def run(label, mode, reader):
        cl = spawn("--role", "client", "--mode", mode, "--port", port, "--file", path)
        raw, _ = lst.accept()
        s = ctx.wrap_socket(raw, server_side=True) if mode == "tls" else raw
        c0, t0, got = cpu(), None, 0
        t0 = time.perf_counter()
        got = reader(s)
        secs, used = time.perf_counter() - t0, cpu() - c0
        s.close()
        cl.communicate()
        rep.row(case, label, secs, plain, got, {"server": used})

    def recv_loop(size):
        def f(s):
            n = 0
            while True:
                b = s.recv(size)
                if not b:
                    return n
                n += len(b)
        return f

    def recv_into(s):
        buf, n = bytearray(1 << 20), 0
        while True:
            k = s.recv_into(buf)
            if not k:
                return n
            n += k

    def chunked(s, wait=False):
        r = receiver.SockReader(s)
        n = 0
        if wait:                  # as in an upload: a poll() before every blocking recv
            r.wait = lambda: wait_data(s)
        try:
            for b in proto.read_chunked(r, trace=proto.Trace() if wait else None):
                n += len(b)
        except EOFError:          # the body has no terminator, as macOS 27's often has none
            pass
        return n

    def wait_data(s):
        p = select.poll()
        p.register(s.fileno(), select.POLLIN)
        p.register(devnull, select.POLLIN)
        p.poll(30000)

    for mode in ("tcp", "tls"):
        run(f"{mode}: recv(64K) loop", mode, recv_loop(1 << 16))
        run(f"{mode}: recv_into(1M) loop", mode, recv_into)
        if mode == "tls":
            run("tls: SockReader + read_chunked", mode, lambda s: chunked(s))
            run("tls: ... + Trace + poll before recv", mode, lambda s: chunked(s, True))
        else:
            run("tcp: SockReader + read_chunked", mode, lambda s: chunked(s))
    lst.close()
    os.close(devnull)


def receive_e2e(rep, case, root, scan, body, frames, label, repeat=1, pace=0):
    """The whole receive path: client process -> TLS -> Receiver -> extractor child -> files in Downloads."""
    srv = Server(root)
    path = feeder_file(root, frames)
    items = json.dumps(scan["items"])
    best = None
    try:
        for _ in range(repeat):
            srv.d.result = None
            p0, k0 = cpu(), children_cpu()
            cl = spawn("--role", "client", "--mode", "upload", "--port", srv.port, "--file", path, "--items", items,
                       "--total", scan["bytes"], "--pace", pace)
            out = json.loads(cl.communicate()[0])
            p1, k1 = cpu(), children_cpu()
            assert out["status"] == 200, out
            assert srv.d.result and not srv.d.result[2], srv.d.result
            secs = out["secs"]
            ext = max(0.0, (k1 - k0) - out["cpu"])
            cur = (secs, {"receiver": p1 - p0, "extractor": ext})
            best = min(best, cur, key=lambda x: x[0]) if best else cur
            for name in os.listdir(os.path.join(srv.home, "Downloads")):      # keep the folder empty
                p = os.path.join(srv.home, "Downloads", name)
                archive._rmtree(p) if os.path.isdir(p) else os.unlink(p)
    finally:
        srv.close()
    rep.row(case, label, best[0], scan["cpio_bytes"], len(body), best[1])
    return best[0]


def send_e2e(rep, case, root, scan, fmt, label, repeat=1):
    """The whole send path: the packer child (cpio) -> the daemon's frame reader -> dvzip encoder -> chunked TLS
    write, as sender.send() runs it, into a sink process that drains the body and answers."""
    cert, key = config.tls_files()
    best = None
    for _ in range(repeat):
        sink = spawn("--role", "sink", "--cert", cert, "--key", key)
        port = int(sink.stdout.readline())
        dev = {"addr": "::1", "port": port, "name": "sink", "id": "sink"}
        me = {"name": "bench", "model": "MacBookPro", "id": "bench"}
        k0, c0, t0 = children_cpu(), cpu(), time.perf_counter()
        packer = subprocess.Popen([sys.executable, "-I", "-c", daemon.PACK, "pack"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, cwd="/")
        packer.stdin.write(json.dumps({"members": scan["members"]}).encode())
        packer.stdin.close()
        try:
            sender.send(dev, scan, sender.read_frames(packer.stdout), IFACE, sender._ctx(), me, lambda *a: None, fmt=fmt)
        finally:
            packer.kill()
            packer.wait()
        secs, used = time.perf_counter() - t0, cpu() - c0
        info = json.loads(sink.stdout.readline())
        sink.kill()
        sink.wait()
        pk = max(0.0, children_cpu() - k0 - info["cpu"])
        cur = (secs, info["bytes"], {"sender": used, "packer": pk, "sink": info["cpu"]})
        best = min(best, cur, key=lambda x: x[0]) if best else cur
    rep.row(case, label, best[0], scan["cpio_bytes"], best[1], best[2])


def send_isolated(rep, case, scan, pieces, args):
    """The send path's parts alone: reading the files into cpio pieces, and the dvzip encoder on those pieces."""
    t = time.perf_counter()
    n = sum(len(p) for p in archive.cpio_stream(scan["members"]))
    rep.row(case, "cpio_stream (read the files)", time.perf_counter() - t, n)
    for name, make in (("DvzipEncoder.frame", lambda: archive.encoder_for("dvzip")[0]),
                       ("GzipEncoder.frame (cpio format)", lambda: archive.encoder_for("cpio")[0])):
        enc, t, wire = make(), time.perf_counter(), 0
        for p in pieces:
            wire += len(enc.frame(p))
        wire += len(enc.close())
        rep.row(case, name, time.perf_counter() - t, sum(map(len, pieces)), wire)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--role", choices=("client", "sink"))
    ap.add_argument("--mode", default="upload")
    ap.add_argument("--port", type=int)
    ap.add_argument("--file")
    ap.add_argument("--items")
    ap.add_argument("--total", type=int, default=0)
    ap.add_argument("--pace", type=float, default=0)
    ap.add_argument("--cert")
    ap.add_argument("--key")
    ap.add_argument("--mb", type=float, default=256, help="payload per case, in MB (default 256)")
    ap.add_argument("--scratch", default=None, help="folder for the temporary files (default: TMPDIR)")
    ap.add_argument("--kinds", default=",".join(CASES), help="cases: " + ", ".join(CASES))
    ap.add_argument("--stages", default="receive,send,parts,paced", help="receive (end to end), send (end to end), "
                    "parts (each stage alone), paced (receive CPU use at 10 and 40 MB/s), variants (record and chunk "
                    "sizes; not in the default)")
    ap.add_argument("--quick", action="store_true", help="32 MB, no repeats")
    ap.add_argument("--parts-repeat", type=int, default=3, help="runs per line of the stages alone; the best is shown")
    ap.add_argument("--repeat", type=int, default=2, help="end to end runs per line; the best is shown")
    ap.add_argument("--out", help="also write the table here")
    a = ap.parse_args()
    if a.role == "client":
        return role_client(a)
    if a.role == "sink":
        return role_sink(a)
    if a.quick:
        a.mb, a.repeat = 32, 1
    stages = set(a.stages.split(","))
    rep = Report()
    scratch = tempfile.mkdtemp(prefix="bench-", dir=a.scratch)
    setup_paths(scratch)
    rep.say(f"omarchy-airdrop loopback benchmark: {a.mb:g} MB payload per case, python {sys.version.split()[0]}, "
            f"{ssl.OPENSSL_VERSION}, {os.cpu_count()} cpus, scratch {scratch}")
    t = time.perf_counter()
    with open(os.path.join(scratch, "disk"), "wb") as f:
        b = os.urandom(1 << 16)
        for _ in range(int(64 * MB) // len(b)):
            f.write(b)
    rep.say(f"scratch disk: {64 * 1.048576 / (time.perf_counter() - t):.0f} MB/s (64 KB writes, no fsync)")
    os.unlink(os.path.join(scratch, "disk"))
    try:
        for case in a.kinds.split(","):
            root = tempfile.mkdtemp(prefix=case + "-", dir=scratch)
            src = os.path.join(root, "src")
            os.makedirs(src)
            scan = make_corpus(src, case, a.mb)
            pieces = list(archive.cpio_stream(scan["members"]))
            cpio = b"".join(pieces)
            recs = macos_records(pieces, 0)
            body = b"".join(recs)
            frames = http_chunks(body, "macos")

            def sub(name):
                d = os.path.join(root, name)
                os.makedirs(d, exist_ok=True)
                return d
            if "receive" in stages:
                rep.head(f"RECEIVE, end to end ({CASES[case]}; macOS chunking, records of one cpio piece)")
                receive_e2e(rep, case, sub("rx"), scan, body, frames, "client -> Receiver -> files", a.repeat)
            if "send" in stages:
                rep.head(f"SEND, end to end ({CASES[case]})")
                send_e2e(rep, case, sub("tx"), scan, "dvzip", "packer -> sender.send (dvzip) -> sink", a.repeat)
                if case != "mixed":
                    send_e2e(rep, case, sub("tx2"), scan, "cpio", "packer -> sender.send (gzip cpio) -> sink", a.repeat)
            if "parts" in stages:
                rep.head(f"RECEIVE stages alone ({CASES[case]})")
                stage_isolated(rep, case, sub("parts"), body, frames, cpio, scan, a)
                stage_tls_read(rep, case, sub("tls"), frames, len(body), len(cpio))
                rep.head(f"SEND stages alone ({CASES[case]})")
                send_isolated(rep, case, scan, pieces, a)
            if "paced" in stages:
                rep.head(f"RECEIVE at a given link speed: CPU use of the receiver and the extractor ({CASES[case]})")
                psc = make_corpus(sub("psrc"), case, min(a.mb, 48))
                pbody = b"".join(macos_records(list(archive.cpio_stream(psc["members"])), 0))
                for pace in (10, 40):
                    receive_e2e(rep, case, sub(f"p{pace}"), psc, pbody, http_chunks(pbody, "macos"),
                                f"paced at {pace} MB/s wire", 1, pace)
            if "variants" in stages:
                rep.head(f"RECEIVE, end to end, other record and chunk sizes ({CASES[case]})")
                for record, plan in ((1 << 16, "32768"), (1 << 16, "262144"), (1 << 18, "macos"), (1 << 20, "macos"),
                                     (1 << 20, "262144")):
                    rbody = b"".join(macos_records(pieces, record))
                    receive_e2e(rep, case, sub(f"v{record}-{plan}"), scan, rbody, http_chunks(rbody, plan),
                                f"records {record >> 10} KB, chunks {plan}", a.repeat)
            archive._rmtree(root)
    finally:
        if a.out:
            with open(a.out, "w") as f:
                f.write("\n".join(rep.lines) + "\n")
        for root, dirs, files in os.walk(scratch, topdown=False):
            for n in files:
                os.unlink(os.path.join(root, n))
            for n in dirs:
                p = os.path.join(root, n)
                os.unlink(p) if os.path.islink(p) else os.rmdir(p)
        os.rmdir(scratch)


if __name__ == "__main__":
    main()
