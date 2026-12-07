# SPDX-License-Identifier: MIT
"""The AirDrop receiver: HTTPS on awdl0 (/Discover, /Ask, /Upload), as macOS 27 senders talk to it.

macOS 27 quirks handled (airdrop-13): request bodies are chunked; sharingd keeps pre-warmed idle TLS connections and
serves one request per connection (one thread per connection, never blocking the accept loop); the /Upload arrives on
a second connection right after the /Ask, before the user answered (it waits here until the answer, matched by its
TransferID header); uploads are application/x-dvzip; the chunked /Upload body's terminator comes with the last data
or not at all (sharingd then waits for our answer: airdrop-18), so an upload ends when its archive is complete, not
when its body does.

Files are written by a child process running as the owner (archive.py extract), never by this root process.
"""
import json
import logging
import os
import select
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

from . import proto
from .config import LIB_DIR

log = logging.getLogger("airdrop.receiver")

REASONS = {100: "Continue", 200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 408: "Request Timeout",
           413: "Payload Too Large", 500: "Internal Server Error", 503: "Service Unavailable", 507: "Insufficient Storage"}

EXTRACT = ("import sys; sys.path.insert(0, %r); from omarchy_airdrop.archive import _main; sys.exit(_main(sys.argv[1:]))"
           % LIB_DIR)


POLL = 0.5          # seconds between checks of a waiting connection for a vanished sender
# TCP keepalive on a waiting /Ask connection: idle seconds, probe interval, probes. macOS's Cancel (and a sender that
# gave up) ends the connection with one RST over AWDL and no FIN; that RST was lost on the air (airdrop-16), and the
# sender then drops anything for that flow without answering. Unanswered probes end the connection within
# idle + interval * probes seconds; a sender that is still waiting answers them.
KEEPALIVE = (2, 2, 4)
CLOSE_WAIT = 2.0    # seconds a finished connection waits for the sender's FIN after ours, so our reply is not reset

_POLLRDHUP = getattr(select, "POLLRDHUP", 0)      # Linux; the fallback below is for development hosts


def peer_gone(sock):
    """True once the peer has closed or reset SOCK. Reads nothing, so a TLS stream stays intact.

    Linux: POLLRDHUP/POLLHUP/POLLERR, which also fire when a TLS close_notify is still unread in front of the FIN.
    Elsewhere (no POLLRDHUP): a FIN is a readable socket whose peek returns b"" (a pending close_notify is not seen)."""
    try:
        fd = sock.fileno()
        if fd < 0:
            return True
        p = select.poll()
        p.register(fd, select.POLLIN | _POLLRDHUP)
        for _fd, ev in p.poll(0):
            if ev & (select.POLLHUP | select.POLLERR | select.POLLNVAL | _POLLRDHUP):
                return True
            if ev & select.POLLIN and not _POLLRDHUP:
                # socket.recv, not sock.recv: an SSLSocket refuses flags, and this must not consume TLS records
                return socket.socket.recv(sock, 1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
        return False
    except (OSError, ValueError):
        return True


def keepalive(sock, idle, interval, probes):
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        idle_opt = getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None)    # macOS name
        if idle_opt:
            sock.setsockopt(socket.IPPROTO_TCP, idle_opt, int(idle))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, int(interval))
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, int(probes))
    except (OSError, AttributeError) as e:
        log.debug("keepalive: %s", e)


def kill(sock):
    """Shut SOCK down at once (both ways), waking any thread blocked on it; the owning thread then closes it.

    socket.socket.shutdown, not sock.shutdown: an SSLSocket's own shutdown() drops its SSL object under the thread that
    is using it."""
    try:
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass


def close_abort(sock):
    """Close with a RST (SO_LINGER 0): for connections cut by stop()/drain(), so that no orphaned socket keeps
    retransmitting its FIN on an interface that is going away (seen after suspend, airdrop-16)."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    except (OSError, ValueError):
        pass
    try:
        sock.close()
    except OSError:
        pass


def close_gently(sock, wait=CLOSE_WAIT):
    """Close a connection we are done with: FIN first, then up to WAIT s for the sender's FIN, then close. Closing with
    unread bytes (a chunked body's end after the cpio trailer, a close_notify) sends a RST, which can make the sender
    drop our last reply before reading it."""
    try:
        socket.socket.shutdown(sock, socket.SHUT_WR)
        end = time.monotonic() + wait
        while not peer_gone(sock) and time.monotonic() < end:
            time.sleep(0.05)
        socket.socket.shutdown(sock, socket.SHUT_RDWR)      # wakes a reader still blocked on it (the upload pump)
    except (OSError, ValueError):
        pass
    try:
        sock.close()
    except OSError:
        pass


class Live:
    """One accepted connection. SOCK is the socket that owns the file descriptor: the raw one during the handshake,
    then the TLS socket (wrap_socket detaches the raw one: its fileno() is -1 and closing it does nothing).
    PHASE: handshake | idle (pre-warmed, or reading a request) | ask (an /Ask waiting for the answer) | held (an /Upload
    waiting for its /Ask's answer) | upload (accepted, data flowing)."""
    __slots__ = ("sock", "phase", "peer", "cut")

    def __init__(self, sock, peer):
        self.sock, self.phase, self.peer, self.cut = sock, "handshake", peer, False

    def kill(self):
        self.cut = True
        kill(self.sock)


class AskSlot:
    def __init__(self, ask, peer, timeout):
        self.id = "A" + os.urandom(5).hex()
        self.ask, self.peer = ask, peer
        self.created = time.time()
        self.expires = self.created + timeout
        self.ev = threading.Event()
        self.result = None           # accepted | declined | timeout | cancelled (the sender's connection ended)
        self.uploaded = threading.Event()
        self._decide = threading.Lock()

    def decide(self, result):
        """First decision wins (an Accept racing a cancel or the timeout gets False)."""
        with self._decide:
            if self.result is not None:
                return False
            self.result = result
            self.ev.set()
            return True

    def wait(self, gone=None):
        """Block until the ask is decided or expires; returns the result.

        GONE, if given, is polled while waiting and returns True once the sender's connection has ended: the ask is
        then closed as "cancelled" for everyone (answers refused, prompt dismissed, state updated)."""
        while True:
            left = self.expires - time.time()
            if left <= 0:
                self.decide("timeout")
                break
            if self.ev.wait(min(left, POLL) if gone else left):
                break
            if gone and gone():
                self.decide("cancelled")
                break
        return self.result

    def to_json(self):
        d = self.ask.to_json()
        d.update({"id": self.id, "expires": self.expires, "peer": self.peer})
        return d


class ExtractorDone(Exception):
    """The extractor has finished (the archive is complete, or it failed) while the body was still being read."""


class SockReader:
    """readline()/read() over a (TLS) socket with its buffer in plain view, in place of sock.makefile().

    WAIT, when set, is called before every blocking recv() (nothing buffered here, nothing decrypted waiting in the TLS
    layer): it returns once the socket is readable, or raises (ExtractorDone, TimeoutError). The upload uses it to stop
    reading the moment the extractor has the whole archive instead of blocking on an end of body that macOS 27 often
    never sends (airdrop-18). read(n) returns what is there (at most N bytes) and blocks only when nothing is."""

    def __init__(self, sock):
        self.sock = sock
        self.buf = bytearray()
        self.wait = None

    def _fill(self):
        if self.wait is not None and not (self.sock.pending() if hasattr(self.sock, "pending") else 0):
            self.wait()
        data = self.sock.recv(1 << 16)
        self.buf += data
        return bool(data)

    def readline(self, limit=-1):
        start = 0
        while True:
            i = self.buf.find(b"\n", start)
            if i >= 0 and (limit < 0 or i < limit):
                n = i + 1
                break
            if 0 <= limit <= len(self.buf):
                n = limit
                break
            start = len(self.buf)
            if not self._fill():
                n = len(self.buf)
                break
        line = bytes(self.buf[:n])
        del self.buf[:n]
        return line

    def read(self, n=-1):
        if n < 0:
            while self._fill():
                pass
            n = len(self.buf)
        elif not self.buf:
            self._fill()
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def close(self):
        pass                        # the socket's owner closes it


def wait_data(sock, out, timeout):
    """SockReader.wait for an upload: until SOCK is readable; ExtractorDone once OUT (the extractor's stdout) is
    readable (it printed its result and is exiting), TimeoutError after TIMEOUT s without either."""
    p = select.poll()
    p.register(sock.fileno(), select.POLLIN)
    p.register(out.fileno(), select.POLLIN)
    ready = dict(p.poll(timeout * 1000))
    if out.fileno() in ready:
        raise ExtractorDone("archive complete")
    if not ready:
        raise TimeoutError(f"no data for {timeout:g} s")


def _write_all(f, data):
    view = memoryview(data)
    while view:
        view = view[f.write(view):]


NO_DATA = 30        # seconds an accepted upload may go without data (AWDL lost the rest of the stream: airdrop-14)


def extract_as(pw, ctype, chunks, tag, reader=None):
    """Feed CHUNKS to `archive extract` running as PW into ~/Downloads; returns (saved paths, bytes).

    Everything read is handed to the extractor at once (an unbuffered pipe: Python 3.14's 128 KiB pipe buffer held the
    end of the archive until the body ended, airdrop-18). The extractor exits as soon as it has the cpio trailer and
    the dvzip record holding it, and READER (the connection's SockReader) then stops reading: macOS 27 often never
    sends the chunked body's terminator (airdrop-18), and AWDL can lose the end of the stream (airdrop-14). Reading
    stops in this same thread, so the caller can answer on the connection right away."""
    downloads = os.path.join(pw.pw_dir, "Downloads")
    env = {"PATH": "/usr/bin:/bin", "HOME": pw.pw_dir, "LANG": "C.UTF-8"}
    creds = {} if pw.pw_uid == os.geteuid() else {"user": pw.pw_uid, "group": pw.pw_gid, "extra_groups": []}
    p = subprocess.Popen([sys.executable, "-I", "-c", EXTRACT, "extract", downloads, ctype, tag], bufsize=0,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         cwd=pw.pw_dir, env=env, umask=0o022, **creds)
    err = None
    if reader is not None:
        reader.wait = lambda: wait_data(reader.sock, p.stdout, NO_DATA)
    try:
        for c in chunks:
            _write_all(p.stdin, c)
    except (BrokenPipeError, ExtractorDone):
        pass                        # the extractor is done (archive complete) or failed: its output says which
    except (OSError, EOFError, ValueError) as e:
        err = e
    finally:
        if reader is not None:
            reader.wait = None
        close = getattr(chunks, "close", None)
        if close:
            close()                 # a generator: ends its reading (and logs its trace) now
        try:
            p.stdin.close()
        except OSError:
            pass
    with p.stdout, p.stderr:
        out = p.stdout.read()       # until the extractor exits
        stderr = p.stderr.read()
    p.wait()
    try:
        res = json.loads(out.decode().strip().splitlines()[-1])
    except (ValueError, IndexError):
        res = None
    if res is not None and "saved" in res:
        return res["saved"], res["bytes"]
    if err:
        raise IOError(f"upload interrupted: {err}")
    if res is None:
        raise IOError(f"extractor failed: {stderr.decode()[-300:]}")
    raise IOError(res["error"])


class Conn:
    def __init__(self, sock, live=None):
        self.sock = sock
        self.live = live or Live(sock, None)
        self.rfile = SockReader(sock)

    def request(self):
        line = self.rfile.readline(8192)
        if not line:
            return None
        parts = line.decode("latin-1").strip().split()
        if len(parts) != 3:
            raise ValueError(f"bad request line {line[:80]!r}")
        headers = {}
        while True:
            h = self.rfile.readline(8192)
            if not h or not h.strip():
                break
            k, _, v = h.decode("latin-1").partition(":")
            headers[k.strip().lower()] = v.strip()
            if len(headers) > 100:
                raise ValueError("too many headers")
        return parts[0], parts[1], headers

    def send(self, status, body=b"", ctype=None, close=False, extra=None):
        h = [f"HTTP/1.1 {status} {REASONS.get(status, 'Status')}", f"Content-Length: {len(body)}"]
        if ctype:
            h.append(f"Content-Type: {ctype}")
        for k, v in (extra or {}).items():
            h.append(f"{k}: {v}")
        if close:
            h.append("Connection: close")
        self.sock.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body)

    def interim(self, status=100):
        self.sock.sendall(f"HTTP/1.1 {status} {REASONS[status]}\r\n\r\n".encode())


class Receiver:
    """hooks: ask(AskSlot) -> None (register + prompt), ask_closed(slot), owner() -> pwd entry,
    received(slot, saved, nbytes, error), discover(peer), refused(peer, kind, why).
    gate: None (Everyone) or a callable body -> (contact name or None, reason) (Contacts Only, contacts.Gate.allow)."""

    def __init__(self, cfg, iface, port, cert, key, hooks):
        self.cfg, self.iface, self.port, self.hooks = cfg, iface, port, hooks
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert, key)
        self.ctx.verify_mode = ssl.CERT_NONE
        self.name, self.model = cfg["name"], cfg["model"]
        self.ask_timeout = float(cfg["ask_timeout"])
        self.slots = {}            # transfer id or slot id -> AskSlot
        self.lock = threading.Lock()
        self.sock = None
        self.running = False
        self.conns = threading.BoundedSemaphore(24)
        self.live = set()          # Live connections; stop() and drain() end them
        self.gone = threading.Condition(self.lock)     # notified when a connection ends
        self.captured = set()
        self.gate = None

    # ------------------------------------------------------------------------------------------------ lifecycle
    def start(self):
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.iface.encode())
        s.bind(("::", self.port))
        s.listen(16)
        self.sock, self.running = s, True
        threading.Thread(target=self._accept, name="receiver-accept", daemon=True).start()
        log.info("receiver listening on [::]:%d (%s)", self.port, self.iface)

    def stop(self, grace=0):
        """End the receive window: stop listening, decline the pending asks (their connections get a 403 and close),
        and shut idle, pre-warmed and handshaking connections at once (sharingd reuses pre-warmed connections later:
        none may outlive the window). Accepted uploads in flight are cut now when GRACE is 0; otherwise they may go on,
        and drain() waits for them (at most GRACE s) and cuts the rest. Returns how many connections are still busy
        (uploads in flight, asks sending their 403)."""
        self.running = False
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            self.sock = None
        with self.lock:
            slots = list({id(s): s for s in self.slots.values()}.values())
            for k in [k for k, v in self.slots.items() if v.result != "accepted"]:
                del self.slots[k]
            # an accepted ask whose /Upload has not started may still send it on an idle connection of that peer
            awaited = {s.peer for s in slots if s.result == "accepted" and not s.uploaded.is_set()} if grace > 0 else set()
            cut = [c for c in self.live if c.phase != "ask" and (grace <= 0 or c.phase == "handshake" or
                                                                  (c.phase == "idle" and c.peer not in awaited))]
        for c in cut:
            c.kill()
        # outside the lock: ask_closed publishes the state, which asks pending() for the lock again
        for slot in slots:
            if slot.decide("declined"):
                self.hooks.ask_closed(slot)
        with self.lock:
            return len([c for c in self.live if c not in cut])

    def _busy(self):
        """(lock held) Connections that still do something after stop(): an upload, or an answer being sent; or an
        accepted ask whose upload has not begun."""
        return (any(c.phase in ("ask", "held", "upload") for c in self.live) or
                any(s.result == "accepted" and not s.uploaded.is_set() for s in self.slots.values()))

    def busy_now(self):
        with self.lock:
            return self._busy()

    def drain(self, timeout):
        """After stop(): wait up to TIMEOUT s for uploads in flight (and 403s being sent) to end, then cut every
        connection left. True when nothing had to be cut but idle ones."""
        end = time.monotonic() + timeout
        with self.gone:
            while True:
                left = end - time.monotonic()
                if left <= 0 or not self.live or not self._busy():
                    break
                self.gone.wait(min(left, 1.0))
            cut = list(self.live)
            clean = not any(c.phase in ("held", "upload") for c in cut)
        for c in cut:
            c.kill()
        if cut:
            log.info("receiver: %d connection(s) cut at the end of the window (%s)", len(cut),
                     ", ".join(sorted(c.phase for c in cut)))
        return clean

    def _accept(self):
        while self.running:
            try:
                c, addr = self.sock.accept()
            except OSError:
                break
            if not self.conns.acquire(blocking=False):
                log.warning("too many connections: refusing one from %s", addr[0])
                c.close()
                continue
            log.debug("connection from %s port %d", addr[0], addr[1])
            threading.Thread(target=self._serve, args=(c, addr), name="receiver-conn", daemon=True).start()

    # ------------------------------------------------------------------------------------------------ requests
    def _serve(self, raw, addr):
        peer = addr[0].split("%")[0]
        live = Live(raw, peer)
        with self.lock:
            added = self.running
            if added:
                self.live.add(live)
        if not added:
            raw.close()
            self.conns.release()
            return
        tls = conn = None
        try:
            raw.settimeout(20)
            with self.lock:
                # from here on tls owns the descriptor (raw is detached), so stop() can cut the handshake too
                tls = live.sock = self.ctx.wrap_socket(raw, server_side=True, do_handshake_on_connect=False)
                if not self.running:
                    return
            tls.do_handshake()
            live.phase = "idle"
            tls.settimeout(180)        # pre-warmed idle connections wait here
            conn = Conn(tls, live)
            while self.running:
                live.phase = "idle"
                req = conn.request()
                if req is None:
                    break
                method, path, headers = req
                log.debug("%s %s from %s port %d (%s)", method, path, peer, addr[1],
                          headers.get("transfer-encoding") or headers.get("content-length"))
                keep = self._handle(conn, method, path, headers, peer)
                if not keep or headers.get("connection", "").lower() == "close":
                    break
        except (OSError, ssl.SSLError, ValueError, EOFError) as e:
            log.debug("connection from %s: %s", peer, e)
        finally:
            if tls is None:
                raw.close()
            elif live.cut:
                close_abort(tls)
            else:
                close_gently(tls)
            with self.lock:
                self.live.discard(live)
                self.gone.notify_all()
            self.conns.release()
            log.debug("connection from %s port %d closed", peer, addr[1])

    def _capture(self, kind, body, peer):
        d = self.cfg.get("capture_dir")
        if not d or (kind, peer) in self.captured:
            return
        self.captured.add((kind, peer))
        try:
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, f"{kind}-{time.strftime('%H%M%S')}.plist"), "wb") as f:
                f.write(body)
        except OSError as e:
            log.warning("capture: %s", e)

    def _handle(self, conn, method, path, headers, peer):
        if method != "POST":
            conn.send(404, close=True)
            return False
        if path == "/Discover":
            body = proto.read_body(conn.rfile, headers)
            self._capture("discover", body, peer)
            gate = self.gate
            if gate is not None:
                who, why = gate(body)
                if who is None:
                    log.info("/Discover from %s: not answered (contacts only: %s)", peer, why)
                    self.hooks.refused(peer, "discover", why)
                    conn.send(200, proto.discover_refused(), "application/octet-stream")
                    return True
                log.info("/Discover from %s: contact %s", peer, who)
            self.hooks.discover(peer)
            conn.send(200, proto.discover_response(self.name, self.model), "application/octet-stream")
            return True
        if path == "/Ask":
            return self._ask(conn, headers, peer)
        if path == "/Upload":
            return self._upload(conn, headers, peer)
        proto.read_body(conn.rfile, headers)
        conn.send(404)
        return True

    def _ask(self, conn, headers, peer):
        body = proto.read_body(conn.rfile, headers)
        self._capture("ask", body, peer)
        try:
            ask = proto.parse_ask(body, peer)
        except Exception as e:
            log.warning("bad /Ask from %s: %s", peer, e)
            conn.send(400, close=True)
            return False
        gate = self.gate
        if gate is not None:
            who, why = gate(ask.raw)
            if who is None:
                log.info("/Ask from %s (%s) refused: contacts only: %s", ask.sender, peer, why)
                self.hooks.refused(peer, "ask", why)
                conn.send(403, close=True)
                return False
            ask.contact = who
        with self.lock:
            pending = [s for s in self.slots.values() if s.result is None]
            if not self.running or len(pending) >= 3 or any(s.peer == peer for s in pending):
                busy = True
            else:
                busy = False
                slot = AskSlot(ask, peer, self.ask_timeout)
                self.slots[slot.id] = slot
                if ask.transfer_id:
                    self.slots[ask.transfer_id] = slot
        if busy:
            log.info("/Ask from %s refused: another ask is pending", peer)
            conn.send(403, close=True)
            return False
        if ask.is_url or not ask.files:
            log.info("/Ask from %s (%s) carries no files (links are not supported): declined", ask.sender, peer)
            slot.decide("declined")
            conn.send(403, close=True)
            return False
        log.info("/Ask %s from %s (%s): %s, %d bytes", slot.id, ask.sender, peer,
                 ", ".join(f["name"] for f in ask.files), ask.bytes)
        conn.live.phase = "ask"
        self.hooks.ask(slot)
        # The sender holds this connection open until we answer: when it ends (cancelled, failed, the sender gave up)
        # the ask is dropped at once, not at the timeout, so no stale prompt can be accepted afterwards. Keepalive
        # probes find a sender whose RST was lost (macOS's Cancel, airdrop-16).
        keepalive(conn.sock, *KEEPALIVE)
        result = slot.wait(gone=lambda: peer_gone(conn.sock))
        self.hooks.ask_closed(slot)
        if result != "accepted":
            self._forget_later(slot)
            if result == "cancelled":
                log.info("/Ask %s from %s: the sender's connection ended before an answer: dropped", slot.id, peer)
            try:
                conn.send(403, close=True)
            except OSError:
                pass                # the sender is gone
            return False
        conn.send(200, proto.ask_response(self.name, self.model), "application/octet-stream")
        if not ask.transfer_id:
            # an older sender uploads after our answer, on this or another connection
            pass
        return True

    def _forget_later(self, slot, delay=300):
        def drop():
            with self.lock:
                for k in [k for k, v in self.slots.items() if v is slot]:
                    del self.slots[k]
        timer = threading.Timer(delay, drop)
        timer.daemon = True
        timer.start()

    def _find_slot(self, tid, peer):
        deadline = time.time() + 10
        while time.time() < deadline:
            with self.lock:
                if tid and tid in self.slots:
                    return self.slots[tid]
                if not tid:
                    cands = [s for s in self.slots.values() if s.peer == peer and not s.uploaded.is_set()]
                    if cands:
                        return max(cands, key=lambda s: s.created)
            time.sleep(0.1)       # the /Upload can overtake its /Ask on the other connection
        return None

    def _upload(self, conn, headers, peer):
        tid = headers.get("transferid")
        slot = self._find_slot(tid, peer)
        if slot is None or slot.peer != peer:
            log.warning("/Upload from %s without a matching /Ask (TransferID %s)", peer, tid)
            conn.send(403, close=True)
            return False
        # The /Ask connection speaks for the sender: when it ends the ask is "cancelled", this wait ends with it and the
        # upload this connection may already hold (the sender writes before we answer) is never read.
        conn.live.phase = "held"
        result = slot.wait()
        if result != "accepted" or slot.uploaded.is_set():
            try:
                conn.send(403, close=True)
            except OSError:
                pass                # the sender is gone
            return False
        slot.uploaded.set()
        conn.live.phase = "upload"
        pw = self.hooks.owner()
        downloads = os.path.join(pw.pw_dir, "Downloads") if pw else None
        need = max(slot.ask.bytes, int(headers.get("totalbytes") or 0))
        try:
            st = os.statvfs(downloads if downloads and os.path.isdir(downloads) else (pw.pw_dir if pw else "/"))
            free = st.f_bavail * st.f_frsize
        except OSError:
            free = None
        if pw is None or (free is not None and free < need + (64 << 20)):
            log.warning("/Upload refused: %s", "no owner" if pw is None else f"{free} bytes free, {need} needed")
            conn.send(507, close=True)
            self.hooks.received(slot, [], 0, "not enough free space" if pw else "no user to receive")
            return False
        if headers.get("expect", "").lower() == "100-continue":
            conn.interim(100)
        # A stalled upload (AWDL drops the rest of the stream: seen with the Studio, airdrop-14) fails after NO_DATA s
        # without data instead of holding the transfer open for the 180 s idle timeout.
        conn.sock.settimeout(NO_DATA)
        ctype = headers.get("content-type", "application/x-cpio")
        log.info("/Upload %s from %s: %s, TotalBytes %s", slot.id, peer, ctype, headers.get("totalbytes"))
        announced = int(headers.get("totalbytes") or 0)
        total = announced or slot.ask.bytes
        slot.conn = conn
        log.debug("/Upload %s headers %s", slot.id, headers)
        trace = proto.Trace()

        def counted(chunks):     # compressed bytes in, reported against TotalBytes (uncompressed): an estimate
            got = 0
            try:
                for c in chunks:
                    got += len(c)
                    self.hooks.upload_progress(slot, min(got, total), total)
                    yield c
            except Exception as e:
                trace.finish(f"{type(e).__name__}: {e}")
                raise
            finally:
                trace.finish("not read further (the extractor stopped)")
                log.debug("/Upload %s body: %s", slot.id, trace.summary())
        try:
            saved, n = extract_as(pw, ctype, counted(proto.body_chunks(conn.rfile, headers, trace=trace)), slot.id,
                                  reader=conn.rfile)
        except Exception as e:
            log.warning("/Upload %s failed: %s", slot.id, e)
            self.hooks.received(slot, [], 0, str(e))
            try:
                conn.send(500, close=True)
            except OSError:
                pass
            return False
        conn.send(200, close=True)
        log.info("/Upload %s: saved %s (%d bytes), answered %.2f s after the last data (body end: %s)", slot.id, saved,
                 n, max(0.0, trace.now() - (trace.last_data or 0)), trace.end[1] if trace.end else "?")
        if (slot.ask.bytes and n != slot.ask.bytes) or (announced and n != announced):
            # not an error: a sender may convert media (HEIC to JPEG) after its /Ask; every cpio entry was complete.
            # (A folder's FileSize in the /Ask is 0.)
            log.info("/Upload %s: %d bytes saved, the /Ask announced %d, TotalBytes %s", slot.id, n, slot.ask.bytes,
                     announced or "-")
        self.hooks.received(slot, saved, n, None)
        self._forget_later(slot, 30)
        conn.live.phase = "idle"
        self._after_answer(conn, slot)
        return False

    def _after_answer(self, conn, slot):
        """Read (and drop) what the sender still sends after our answer, for up to CLOSE_WAIT s, until its FIN: the rest
        of a body we stopped reading (the chunked terminator, when it comes at all) must not turn our close into a
        RST. Logged at debug: this is where macOS 27's end of the upload shows (airdrop-18)."""
        got, n, how = bytearray(), 0, "nothing more"
        t0 = time.monotonic()
        try:
            while True:
                left = t0 + CLOSE_WAIT - time.monotonic()
                if left <= 0:
                    how = "still open"
                    break
                conn.sock.settimeout(left)
                b = conn.rfile.read(4096)
                if not b:
                    how = "FIN"
                    break
                n += len(b)
                got += b[:64 - len(got)]
        except TimeoutError:
            how = "still open"
        except (OSError, ssl.SSLError, ValueError) as e:
            how = f"{type(e).__name__}: {e}"
        log.debug("/Upload %s after the answer: %d bytes %r, then %s (%.2f s)", slot.id, n, bytes(got), how,
                  time.monotonic() - t0)

    def answer(self, slot_id, accept):
        with self.lock:
            slot = self.slots.get(slot_id)
        if not slot:
            return False, "no such ask"
        if not slot.decide("accepted" if accept else "declined"):
            return False, "cancelled by the sender" if slot.result == "cancelled" else "already answered"
        return True, None

    def all_slots(self):
        with self.lock:
            return list({id(s): s for s in self.slots.values()}.values())

    def cancel(self, slot):
        if slot.decide("declined"):
            return True, None
        c = getattr(slot, "conn", None)
        if c is not None:
            try:
                c.sock.shutdown(socket.SHUT_RDWR)      # aborts the upload; the extractor removes its staging folder
            except OSError:
                pass
            return True, None
        return False, "already finished"

    def pending(self):
        with self.lock:
            seen, out = set(), []
            for s in self.slots.values():
                if s.result is None and s.id not in seen:
                    seen.add(s.id)
                    out.append(s)
            return out
