# SPDX-License-Identifier: MIT
"""AirDrop HTTP bodies (binary plists) and the small HTTP/1.1 helpers macOS 27 needs.

We never send SenderRecordData / ReceiverRecordData (an Apple ID validation record); a sender's record is only read,
for the Contacts Only receive filter (contacts.py).
"""
import json
import plistlib
import time
import uuid

MAX_PLIST_BODY = 4 << 20


def _bplist(d):
    return plistlib.dumps(d, fmt=plistlib.FMT_BINARY)


def media_capabilities():
    # No codecs or containers announced: senders convert HEIC/HEVC to JPEG/H.264, which every Linux app opens.
    return json.dumps({"Version": 1}, separators=(",", ":")).encode()


# ---------------------------------------------------------------------------------------------------------- receiver

def discover_response(name, model):
    return _bplist({"ReceiverComputerName": name, "ReceiverModelName": model,
                    "ReceiverMediaCapabilities": media_capabilities()})


def discover_refused():
    """Contacts Only, sender not a contact: no name, so the sender does not list us (owly SPEC DISC-2)."""
    return _bplist({"StatusCode": 401})


def ask_response(name, model):
    return _bplist({"ReceiverComputerName": name, "ReceiverModelName": model})


class Ask:
    """An incoming /Ask, reduced to what the prompt and the upload need."""

    def __init__(self, d, peer=None):
        self.raw = d
        self.peer = peer
        tid = d.get("TransferID")
        self.transfer_id = (tid.get("id") if isinstance(tid, dict) else tid) or None
        self.sender = str(d.get("SenderComputerName") or "Unknown device")
        self.sender_model = d.get("SenderModelName") or None
        self.sender_id = d.get("SenderID") or None
        self.bundle = d.get("BundleID") or None
        self.files = []
        for f in d.get("Files") or []:
            if not isinstance(f, dict):
                continue
            self.files.append({"name": str(f.get("FileName") or "file"), "type": f.get("FileType") or None,
                               "size": int(f.get("FileSize") or 0), "dir": bool(f.get("FileIsDirectory"))})
        self.items = [str(x) for x in (d.get("Items") or []) if isinstance(x, (str, bytes))]
        self.bytes = sum(f["size"] for f in self.files)
        self.contact = None          # the matching contact's name, when receiving from contacts only

    @property
    def is_url(self):
        return not self.files and bool(self.items)

    def to_json(self):
        return {"sender": self.sender, "sender_model": self.sender_model, "files": self.files, "items": self.items,
                "bytes": self.bytes, "transfer_id": self.transfer_id, "contact": self.contact}


def parse_ask(body, peer=None):
    if len(body) > MAX_PLIST_BODY:
        raise ValueError("ask body too large")
    d = plistlib.loads(body)
    if not isinstance(d, dict):
        raise ValueError("ask body is not a dictionary")
    return Ask(d, peer)


# ---------------------------------------------------------------------------------------------------------- sender

def discover_request():
    return _bplist({})


def new_transfer_id():
    return str(uuid.uuid4()).upper()


def ask_request(transfer_id, sender_name, sender_model, sender_id, items):
    """items: [{"name", "type", "size", "dir"}] (top level entries, as archive.scan returns)."""
    return _bplist({
        "TransferID": {"id": transfer_id},
        "TransferType": {"files": {}},
        "Items": [],
        "SenderComputerName": sender_name,
        "SenderModelName": sender_model,
        "SenderID": sender_id,
        "BundleID": "com.apple.finder",
        "ConvertMediaFormats": False,
        "Files": [{"FileName": i["name"], "FileType": i["type"], "FileBomPath": "./" + i["name"],
                   "FileIsDirectory": bool(i["dir"]), "FileSize": int(i["size"]),
                   "ShouldConvertMediaFormats": False} for i in items],
    })


def parse_discover_response(body):
    d = plistlib.loads(body) if body else {}
    if not isinstance(d, dict):
        raise ValueError("discover response is not a dictionary")
    return {"name": d.get("ReceiverComputerName"), "model": d.get("ReceiverModelName"),
            "keys": sorted(d)}


def device_kind(model):
    m = (model or "").lower()
    if "iphone" in m:
        return "iphone"
    if "ipad" in m:
        return "ipad"
    if "mac" in m or "imac" in m:
        return "mac"
    if "vision" in m or "reality" in m:
        return "vision"
    return "unknown"


# ---------------------------------------------------------------------------------------------------------- HTTP

class Trace:
    """How a request body was framed on the wire (the decrypted stream), for the debug log: chunk sizes, when each
    framing line came, the data bytes and how the body ended (terminator, EOF, timeout, or not read to its end).
    Written by the reading thread, summarized by whoever logs it."""

    KEEP = 8                    # framing events kept in full (the last ones: the end of the upload is what matters)

    def __init__(self):
        self.t0 = time.monotonic()
        self.sizes = []         # chunk sizes in order (one entry per framing line)
        self.data = 0
        self.last_data = None   # seconds from the start to the last data byte
        self.events = []        # (seconds, what), the last KEEP
        self.end = None

    def now(self):
        return round(time.monotonic() - self.t0, 3)

    def event(self, what):
        self.events.append((self.now(), what))
        del self.events[:-self.KEEP]

    def got(self, n):
        self.data += n
        self.last_data = self.now()

    def finish(self, how):
        if self.end is None:
            self.end = (self.now(), how)

    def summary(self):
        s = self.sizes
        runs, i = [], 0
        while i < len(s):
            j = i
            while j < len(s) and s[j] == s[i]:
                j += 1
            runs.append(f"{s[i]}x{j - i}" if j - i > 1 else str(s[i]))
            i = j
        shown = runs if len(runs) <= 12 else runs[:6] + ["…"] + runs[-6:]
        return (f"{len(s)} chunks [{' '.join(shown)}], {self.data} data bytes, last data at {self.last_data}s; "
                f"end {self.end}; last framing {self.events}")


def read_chunked(rfile, limit=None, trace=None):
    """Iterate the chunks of a Transfer-Encoding: chunked body."""
    total = 0
    while True:
        line = rfile.readline(1024)
        if not line:
            if trace:
                trace.finish("eof before a chunk-size line")
            raise EOFError("connection closed inside a chunked body")
        n = int(line.split(b";")[0].strip() or b"0", 16)
        if trace:
            trace.sizes.append(n)
            trace.event(line)
        if n == 0:
            while True:
                t = rfile.readline(1024)
                if trace:
                    trace.event(t)
                if not t or not t.strip():
                    if trace:
                        trace.finish("terminator" if t else "terminator, then eof")
                    return
        total += n
        if limit is not None and total > limit:
            raise ValueError("body too large")
        left = n
        while left:
            b = rfile.read(min(left, 1 << 16))
            if not b:
                if trace:
                    trace.finish(f"eof inside a chunk ({left} bytes missing)")
                raise EOFError("connection closed inside a chunk")
            left -= len(b)
            if trace:
                trace.got(len(b))
            yield b
        crlf = rfile.readline(16)
        if trace and crlf != b"\r\n":
            trace.event(b"after chunk: " + crlf)


def read_length(rfile, n, limit=None, trace=None):
    if limit is not None and n > limit:
        raise ValueError("body too large")
    while n:
        b = rfile.read(min(n, 1 << 16))
        if not b:
            if trace:
                trace.finish(f"eof ({n} bytes missing)")
            raise EOFError("connection closed inside the body")
        n -= len(b)
        if trace:
            trace.got(len(b))
        yield b
    if trace:
        trace.finish("content-length reached")


def body_chunks(rfile, headers, limit=None, trace=None):
    """headers: a mapping with lower-case keys."""
    if headers.get("transfer-encoding", "").lower() == "chunked":
        return read_chunked(rfile, limit, trace)
    return read_length(rfile, int(headers.get("content-length") or 0), limit, trace)


def read_body(rfile, headers, limit=MAX_PLIST_BODY):
    return b"".join(body_chunks(rfile, headers, limit))


def read_response(rfile):
    """(status, reason, headers, body) of one HTTP/1.1 response; 1xx responses are skipped."""
    while True:
        line = rfile.readline(8192)
        if not line:
            raise EOFError("no response")
        parts = line.decode("latin-1").strip().split(" ", 2)
        status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        headers = {}
        while True:
            h = rfile.readline(8192)
            if not h or not h.strip():
                break
            k, _, v = h.decode("latin-1").partition(":")
            headers[k.strip().lower()] = v.strip()
        if 100 <= status < 200:
            continue
        body = read_body(rfile, headers) if (headers.get("transfer-encoding") or headers.get("content-length")) else b""
        return status, (parts[2] if len(parts) > 2 else ""), headers, body
