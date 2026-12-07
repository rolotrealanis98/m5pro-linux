# SPDX-License-Identifier: MIT
"""The AirDrop sender: discovery on awdl0 and /Discover, /Ask, /Upload as macOS 27 expects (airdrop-13):

- receivers serve one request per TLS connection: /Discover, /Ask and /Upload each get a new connection;
- /Ask carries TransferID {id}, TransferType {files}, Items [], Files [...]; the /Upload (headers TransferID and
  TotalBytes) follows at once on another connection, without waiting for the /Ask reply, which comes only after the
  user accepted;
- the receiver's SYN-ACK sometimes misses our AWDL windows: connects are retried.
"""
import logging
import os
import socket
import ssl
import struct
import threading
import time

from . import archive, mdns, proto

log = logging.getLogger("airdrop.sender")


class SendError(RuntimeError):
    pass


class Declined(SendError):
    pass


class Cancelled(SendError):
    pass


def read_frames(stream):
    """The cpio pieces of `archive pack`'s output on STREAM: [be32 length][piece] frames, as it writes them."""
    while True:
        h = stream.read(4)
        if len(h) < 4:
            return
        n = struct.unpack(">I", h)[0]
        b = stream.read(n)
        if len(b) < n:
            raise SendError("reading the files failed")
        yield b


def _ctx(cert=None, key=None):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    if cert and key:
        ctx.load_cert_chain(cert, key)
    return ctx


class Client:
    def __init__(self, addr, port, iface, ctx, timeout=20, tries=4):
        last = None
        for attempt in range(tries):
            try:
                raw = socket.create_connection((f"{addr}%{iface}", port), timeout=timeout)
                break
            except OSError as e:
                last = e
                log.info("connect to [%s]:%d try %d: %s", addr, port, attempt + 1, e)
                time.sleep(0.5)
        else:
            raise SendError(f"cannot connect to [{addr}]:{port}: {last}")
        self.s = ctx.wrap_socket(raw)
        self.f = self.s.makefile("rb")
        self.host = f"[{addr}]:{port}"

    def head(self, path, ctype, length=None, extra=None):
        h = [f"POST {path} HTTP/1.1", f"Host: {self.host}", f"Content-Type: {ctype}", "Connection: keep-alive",
             "Accept: */*", "User-Agent: AirDrop/1.0", "Accept-Language: en-us"]
        for k, v in (extra or {}).items():
            h.append(f"{k}: {v}")
        h.append(f"Content-Length: {length}" if length is not None else "Transfer-Encoding: chunked")
        self.s.sendall(("\r\n".join(h) + "\r\n\r\n").encode())

    def post(self, path, body, ctype="application/octet-stream"):
        self.head(path, ctype, len(body))
        self.s.sendall(body)

    def chunk(self, data):
        if data:
            self.s.sendall(b"%x\r\n" % len(data) + data + b"\r\n")

    def end_chunks(self):
        self.s.sendall(b"0\r\n\r\n")

    def response(self, timeout):
        self.s.settimeout(timeout)
        return proto.read_response(self.f)

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def discover(adv, iface, ctx):
    """POST /Discover to one advertiser; a device dict or None."""
    try:
        c = Client(adv["addr"], adv["port"], iface, ctx, timeout=10, tries=3)
    except SendError as e:
        log.info("discover %s: %s", adv["id"], e)
        return None
    try:
        c.post("/Discover", proto.discover_request())
        st, _r, _h, body = c.response(15)
        if st != 200:
            log.info("discover %s: HTTP %d", adv["id"], st)
            return None
        d = proto.parse_discover_response(body)
        if not d.get("name"):
            return None
        return {"id": adv["id"], "name": d["name"], "model": d["model"], "kind": proto.device_kind(d["model"]),
                "addr": adv["addr"], "port": adv["port"]}
    except (OSError, EOFError, ValueError) as e:
        log.info("discover %s: %s", adv["id"], e)
        return None
    finally:
        c.close()


def find_devices(iface, secs, ctx, own_instance=None, stop=None, want=None, on_device=None, only=None):
    """Browse for SECS, /Discover each advertiser once. WANT (name or id): return as soon as that device answered.
    ONLY (a set of mDNS ids / fe80 addresses, from the last scan): /Discover no other advertiser."""
    devices, tried = {}, set()
    end = time.monotonic() + secs
    while time.monotonic() < end and not (stop and stop.is_set()):
        advs = mdns.browse(iface, min(6.0, max(1.0, end - time.monotonic())), stop=stop, own_instance=own_instance)
        for a in advs:
            if a["id"] in tried or (only and not ({a["id"], a["addr"], a["from"]} & only)):
                continue
            tried.add(a["id"])
            d = discover(a, iface, ctx)
            if d:
                devices[d["id"]] = d
                if on_device:
                    on_device(d)
                if want and matches(d, want):
                    return list(devices.values())
    return list(devices.values())


def matches(dev, want):
    w = want.strip().lower()
    return w in (dev["id"].lower(), dev["name"].lower(), dev["addr"].lower()) or \
        w.replace("'", "’") == dev["name"].lower()


def pick(devices, want):
    if want:
        exact = [d for d in devices if matches(d, want)]
        if exact:
            return exact[0]
        part = [d for d in devices if want.lower() in d["name"].lower().replace("’", "'")]
        if len(part) == 1:
            return part[0]
        raise SendError(f"no device named {want!r} (found: {', '.join(d['name'] for d in devices) or 'none'})")
    if len(devices) == 1:
        return devices[0]
    if not devices:
        raise SendError("no AirDrop devices found (receiver awake, screen on, AirDrop set to Everyone?)")
    raise SendError(f"several devices found, choose one with --to: {', '.join(d['name'] for d in devices)}")


def send(dev, scanned, chunks, iface, ctx, me, progress, fmt="dvzip", ask_timeout=185, cancel=None):
    """Ask + pipelined Upload to DEV. scanned: archive.scan() result; chunks: iterator of cpio pieces (one dvzip
    record each, as archive.cpio_stream yields them).
    progress(phase, detail, sent, total). Returns when the receiver confirmed the upload."""
    tid = proto.new_transfer_id()
    total = scanned["cpio_bytes"]
    ask_body = proto.ask_request(tid, me["name"], me["model"], me["id"], scanned["items"])
    progress("ask", f"waiting for {dev['name']} to accept", 0, total)
    ask = Client(dev["addr"], dev["port"], iface, ctx)
    ask.post("/Ask", ask_body)
    result = {}

    def wait_ask():
        try:
            result["ask"] = ask.response(ask_timeout)[0]
        except (OSError, EOFError, ValueError) as e:
            result["ask_err"] = e

    t = threading.Thread(target=wait_ask, daemon=True)
    t.start()
    up = None
    socks = [ask]

    def watch_cancel():          # closing the sockets ends the blocking reads and writes below
        if cancel is not None:
            cancel.wait()
            for c in socks:
                try:
                    c.s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
    if cancel is not None:
        threading.Thread(target=watch_cancel, daemon=True).start()
    try:
        up = Client(dev["addr"], dev["port"], iface, ctx)
        socks.append(up)
        if cancel is not None and cancel.is_set():
            raise Cancelled("cancelled")
        enc, ctype = archive.encoder_for(fmt)
        up.head("/Upload", ctype, None, {"TransferID": tid, "TotalBytes": str(scanned["bytes"])})
        up.s.settimeout(ask_timeout)
        sent, last = 0, 0.0
        records = enc.records(chunks)
        try:
            for n, rec in records:
                if "ask" in result and result["ask"] != 200:
                    raise Declined(f"{dev['name']} declined")
                up.chunk(rec)
                sent += n
                if time.monotonic() - last > 0.5:
                    last = time.monotonic()
                    progress("upload" if result.get("ask") == 200 else "ask", "", sent, total)
        finally:
            records.close()          # ends the compression threads at once, whichever way the loop ended
        up.chunk(enc.close())
        up.end_chunks()
        progress("upload", "sent, waiting for the receiver", sent, total)
        st, reason, _h, _b = up.response(ask_timeout)
    except (OSError, EOFError) as e:
        if cancel is not None and cancel.is_set():
            raise Cancelled("cancelled") from None
        t.join(2)
        if "ask" in result and result["ask"] != 200:
            raise Declined(f"{dev['name']} declined") from None
        raise SendError(f"upload: {e}") from None
    finally:
        if up:
            up.close()
    t.join(30)
    ask.close()
    if cancel is not None:
        cancel.set()             # ends watch_cancel; the transfer is over
    if st != 200:
        if result.get("ask") not in (None, 200):
            raise Declined(f"{dev['name']} declined")
        raise SendError(f"upload: HTTP {st} {reason}")
    if result.get("ask") not in (None, 200):
        raise SendError(f"ask: HTTP {result['ask']}")
    return tid
