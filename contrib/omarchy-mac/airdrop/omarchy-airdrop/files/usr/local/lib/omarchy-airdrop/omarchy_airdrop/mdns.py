# SPDX-License-Identifier: MIT
"""mDNS for our services (_airdrop._tcp; AirPlay's _airplay._tcp and _raop._tcp) on awdl0 only (no avahi: avahi would announce on every interface and use NM's addresses).

Responder: answers PTR/SRV/TXT/AAAA for its instances, announces at start (3x, 1 s apart) then every 10 s, says
goodbye (TTL 0) at stop. The AAAA is only the EUI-64 link-local address of awdl0's MAC: macOS routes an AWDL peer only
at fe80::<eui64(mac)>.

Browser: one-shot ("legacy") queries from an ephemeral port; the unicast answers are read with AF_PACKET below the
firewall (ufw drops UDP to ephemeral ports on awdl0, and port 5353 is shared with the responder).
"""
import logging
import select
import socket
import struct
import threading
import time

log = logging.getLogger("airdrop.mdns")

MDNS_ADDR, MDNS_PORT = "ff02::fb", 5353
STYPE = "_airdrop._tcp.local"
T_A, T_PTR, T_TXT, T_AAAA, T_SRV, T_ANY = 1, 12, 16, 28, 33, 255


def encode_name(n):
    out = b""
    for label in n.rstrip(".").split("."):
        b = label.encode()
        out += bytes([len(b)]) + b
    return out + b"\0"


def read_name(pkt, off):
    labels, end, jumps = [], None, 0
    while True:
        n = pkt[off]
        if n & 0xC0 == 0xC0:
            if end is None:
                end = off + 2
            off = ((n & 0x3F) << 8) | pkt[off + 1]
            jumps += 1
            if jumps > 32:
                raise ValueError("name compression loop")
            continue
        off += 1
        if n == 0:
            break
        labels.append(pkt[off:off + n].decode("utf-8", "replace"))
        off += n
    return ".".join(labels), (end if end is not None else off)


def parse_records(pkt):
    """[(name lower-case, type, value)] of every answer/authority/additional record."""
    qd, an, ns, ar = struct.unpack(">HHHH", pkt[4:12])
    off = 12
    for _ in range(qd):
        _, off = read_name(pkt, off)
        off += 4
    out = []
    for _ in range(an + ns + ar):
        name, off = read_name(pkt, off)
        rtype, _cls, ttl, rdlen = struct.unpack(">HHIH", pkt[off:off + 10])
        off += 10
        rd = pkt[off:off + rdlen]
        val = rd
        if rtype == T_PTR:
            val, _ = read_name(pkt, off)
        elif rtype == T_SRV:
            _prio, _w, port = struct.unpack(">HHH", rd[:6])
            tgt, _ = read_name(pkt, off + 6)
            val = (port, tgt)
        elif rtype == T_AAAA:
            val = socket.inet_ntop(socket.AF_INET6, rd)
        elif rtype == T_TXT:
            items, i = [], 0
            while i < len(rd):
                items.append(rd[i + 1:i + 1 + rd[i]].decode("utf-8", "replace"))
                i += 1 + rd[i]
            val = items
        out.append((name.lower(), rtype, val, ttl))
        off += rdlen
    return out


def parse_questions(pkt):
    qd = struct.unpack(">H", pkt[4:6])[0]
    off, out = 12, []
    for _ in range(qd):
        n, off = read_name(pkt, off)
        qt, qc = struct.unpack(">HH", pkt[off:off + 4])
        off += 4
        out.append((n.lower(), qt, bool(qc & 0x8000)))
    return out


def eui64_ll(mac):
    """fe80::<EUI-64 of MAC> as 16 bytes."""
    b = bytes.fromhex(mac.replace(":", ""))
    return b"\xfe\x80" + bytes(6) + bytes([b[0] ^ 2]) + b[1:3] + b"\xff\xfe" + b[3:]


def eui64_str(mac):
    return socket.inet_ntop(socket.AF_INET6, eui64_ll(mac))


def iface_has_addr(iface, addr16):
    try:
        with open("/proc/net/if_inet6") as f:
            for line in f:
                p = line.split()
                if len(p) >= 6 and p[5] == iface and bytes.fromhex(p[0]) == addr16:
                    return True
    except OSError:
        pass
    return False


def iface_mac(iface):
    with open(f"/sys/class/net/{iface}/address") as f:
        return f.read().strip()


def _rr(name, rtype, data, ttl, flush=True):
    """NAME: a dotted name, or already encoded (bytes)."""
    return (name if isinstance(name, bytes) else encode_name(name)) + struct.pack(">HHIH", rtype, 0x8001 if flush else 1, ttl, len(data)) + data


def txt_rdata(items):
    """TXT rdata from a list of str/bytes items (each at most 255 bytes); an empty TXT is one zero byte."""
    out = b""
    for it in items:
        b = it.encode() if isinstance(it, str) else bytes(it)
        out += bytes([min(len(b), 255)]) + b[:255]
    return out or b"\0"


def txt_items(rdata):
    """The items of TXT rdata (bytes), as str."""
    items, i = [], 0
    while i < len(rdata):
        n = rdata[i]
        if n:
            items.append(rdata[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n
    return items


class Service:
    """One DNS-SD instance: INSTANCE.STYPE (e.g. "Living room" + "_airplay._tcp.local") on PORT with TXT items."""

    def __init__(self, instance, stype, port, txt):
        self.instance, self.stype, self.port, self.txt = instance, stype, int(port), list(txt)
        self.sname = f"{instance}.{stype}"
        b = instance.encode()[:63]                       # one label, dots and all ("Rolo's TV 2.0")
        self.wire = bytes([len(b)]) + b + encode_name(stype)


class Responder(threading.Thread):
    """Answers for SERVICES on IFACE only, all on host HOST.local with the EUI-64 address of IFACE's MAC.
    Responder(iface, instance, host, port[, flags]) is the AirDrop form (one _airdrop._tcp instance, TXT flags=N)."""

    def __init__(self, iface, instance=None, host=None, port=None, flags=0x88, every=10.0, services=None, name=None):
        super().__init__(name=name or "mdns-responder", daemon=True)
        self.iface, self.every = iface, every
        self.services = list(services or [])
        if instance is not None:
            self.services.insert(0, Service(instance, STYPE, port, [f"flags={flags}"]))
        if not self.services:
            raise ValueError("no service to announce")
        # AirDrop form kept as attributes (tests and callers read them)
        self.instance, self.port = self.services[0].instance, self.services[0].port
        self.sname = self.services[0].sname
        self.hname = f"{host}.local"
        self.stop_ev = threading.Event()
        self.sock = None
        self.answered = 0

    def _addr(self):
        try:
            a = eui64_ll(iface_mac(self.iface))
        except OSError:
            return None
        return a if iface_has_addr(self.iface, a) else None

    def build(self, want, ttl=120):
        """WANT: set of ("ptr"|"srv"|"txt", service index) and "aaaa" (an index-less "ptr"/"srv"/"txt" means
        service 0, the AirDrop form)."""
        want = {(w, 0) if w in ("ptr", "srv", "txt") else w for w in want}
        addr = self._addr()
        an, ad = [], []
        aaaa = _rr(self.hname, T_AAAA, addr, ttl) if addr else None
        for i, sv in enumerate(self.services):
            srv = _rr(sv.wire, T_SRV, struct.pack(">HHH", 0, 0, sv.port) + encode_name(self.hname), ttl)
            txt = _rr(sv.wire, T_TXT, txt_rdata(sv.txt), 4500 if ttl else 0)
            if ("ptr", i) in want:
                an.append(_rr(sv.stype, T_PTR, sv.wire, 4500 if ttl else 0, flush=False))
                ad += [srv, txt] + ([aaaa] if aaaa else [])
            if ("srv", i) in want:
                an.append(srv)
                if aaaa:
                    ad.append(aaaa)
            if ("txt", i) in want:
                an.append(txt)
        if "aaaa" in want and aaaa:
            an.append(aaaa)
        ad = [r for k, r in enumerate(ad) if r not in an and r not in ad[:k]]
        return struct.pack(">HHHHHH", 0, 0x8400, 0, len(an), 0, len(ad)) + b"".join(an) + b"".join(ad)

    def wants(self, pkt):
        """(set of wanted records, any QU question). The AirDrop-only form returns plain "ptr"/"srv"/"txt"."""
        want, qu = set(), False
        for qn, qt, unicast in parse_questions(pkt):
            hit = False
            for i, sv in enumerate(self.services):
                if qn == sv.stype.lower() and qt in (T_PTR, T_ANY):
                    want.add(("ptr", i)); hit = True
                elif qn == sv.sname.lower() and qt in (T_SRV, T_ANY, T_TXT):
                    if qt in (T_SRV, T_ANY):
                        want.add(("srv", i))
                    if qt in (T_TXT, T_ANY):
                        want.add(("txt", i))
                    hit = True
            if qn == self.hname.lower() and qt in (T_AAAA, T_ANY):
                want.add("aaaa"); hit = True
            if hit:
                qu |= unicast
        if len(self.services) == 1:
            want = {w[0] if isinstance(w, tuple) else w for w in want}
        return want, qu

    def announce_set(self):
        return {("ptr", i) for i in range(len(self.services))}

    def _open(self):
        idx = socket.if_nametoindex(self.iface)
        s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, self.iface.encode())
        s.bind(("::", MDNS_PORT))
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_JOIN_GROUP,
                     socket.inet_pton(socket.AF_INET6, MDNS_ADDR) + struct.pack("@I", idx))
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, idx)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 0)
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_UNICAST_HOPS, 255)
        return s, idx

    def _send(self, pkt, dst=None):
        try:
            self.sock.sendto(pkt, dst or (MDNS_ADDR, MDNS_PORT, 0, self.idx))
            return True
        except OSError as e:
            log.debug("send failed: %s", e)
            return False

    def run(self):
        try:
            self.sock, self.idx = self._open()
        except OSError as e:
            log.error("cannot open mDNS socket on %s: %s", self.iface, e)
            return
        log.info("announcing %s -> %s on %s", ", ".join(f"{sv.sname}:{sv.port}" for sv in self.services), self.hname,
                 self.iface)
        t_next, n = time.monotonic(), 0
        while not self.stop_ev.is_set():
            now = time.monotonic()
            if now >= t_next:
                if self._addr() is not None:
                    self._send(self.build(self.announce_set()))
                n += 1
                t_next = now + (1.0 if n < 3 else self.every)
            r, _, _ = select.select([self.sock], [], [], max(0.05, min(0.5, t_next - time.monotonic())))
            if not r:
                continue
            try:
                pkt, src = self.sock.recvfrom(9000)
                if len(pkt) < 12 or struct.unpack(">H", pkt[2:4])[0] & 0x8000:
                    continue
                want, qu = self.wants(pkt)
            except (OSError, IndexError, ValueError, struct.error, UnicodeError):
                continue
            if not want:
                continue
            try:                             # never let one odd packet end the responder
                resp = self.build(want)
                if src[1] != MDNS_PORT:          # legacy unicast query: echo the id and the questions
                    qd = struct.unpack(">H", pkt[4:6])[0]
                    off = 12
                    for _ in range(qd):
                        _, off = read_name(pkt, off)
                        off += 4
                    resp = pkt[:2] + resp[2:4] + struct.pack(">H", qd) + resp[6:12] + pkt[12:off] + resp[12:]
                    self._send(resp, src)
                else:
                    self._send(resp, (src[0], src[1], 0, self.idx) if qu else None)
                self.answered += 1
                log.debug("query from %s for %s%s", src[0], sorted(map(str, want)), " QU" if qu else "")
            except Exception as e:
                log.warning("answering %s: %s", src[0], e)
        try:
            if self._addr() is not None:
                self._send(self.build(self.announce_set(), ttl=0))
        finally:
            self.sock.close()

    def stop(self):
        self.stop_ev.set()
        self.join(3)


def browse(iface, secs, stop=None, own_instance=None, want_from=None):
    """Advertisers of _airdrop._tcp on IFACE heard within SECS: [{instance, port, host, addr, from, txt}].
    Returns early once an advertiser whose packets came from WANT_FROM (an fe80 address) is complete."""
    idx = socket.if_nametoindex(iface)
    s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, iface.encode())
    s.bind(("::", 0))
    myport = s.getsockname()[1]
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, idx)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, 255)
    s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, 0)
    raw = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x86DD))
    raw.bind((iface, 0))
    ptr, srv, txt, aaaa, src = {}, {}, {}, {}, {}
    end, nextq, qid = time.monotonic() + secs, 0.0, 0x1300
    try:
        while time.monotonic() < end and not (stop and stop.is_set()):
            if time.monotonic() >= nextq:
                missing = [p for p in ptr if p not in srv]
                q = struct.pack(">HHHHHH", qid, 0, 1 + len(missing), 0, 0, 0) + encode_name(STYPE) + struct.pack(">HH", T_PTR, 1)
                for inst in missing:
                    q += encode_name(inst) + struct.pack(">HH", T_SRV, 1)
                try:
                    s.sendto(q, (MDNS_ADDR, MDNS_PORT, 0, idx))
                except OSError as e:
                    log.debug("query send: %s", e)
                nextq = time.monotonic() + 2
            r, _, _ = select.select([raw], [], [], 0.3)
            if not r:
                continue
            frame = raw.recv(9000)
            if len(frame) < 62 or frame[12:14] != b"\x86\xdd" or frame[20] != 17:
                continue
            sport, dport = struct.unpack(">HH", frame[54:58])
            if sport != MDNS_PORT or dport != myport:
                continue
            pkt = frame[62:]
            frm = socket.inet_ntop(socket.AF_INET6, frame[22:38])
            if len(pkt) < 12 or not (struct.unpack(">H", pkt[2:4])[0] & 0x8000):
                continue
            try:
                rrs = parse_records(pkt)
            except (IndexError, ValueError, struct.error):
                continue
            for name, rtype, val, ttl in rrs:
                if rtype == T_PTR and name == STYPE.lower() and ttl:
                    inst = val.lower()
                    if own_instance and inst.startswith(own_instance.lower() + "."):
                        continue
                    ptr[inst] = True
                    src.setdefault(inst, frm)
                elif rtype == T_SRV:
                    srv[name] = val
                elif rtype == T_TXT:
                    txt[name] = val
                elif rtype == T_AAAA and val.startswith("fe80"):
                    aaaa[name] = val
            if want_from and any(src.get(i) == want_from and i in srv for i in ptr):
                break
    finally:
        s.close()
        raw.close()
    out = []
    for inst in ptr:
        if inst in srv:
            port, tgt = srv[inst]
            out.append({"instance": inst, "id": inst.split(".")[0], "port": port, "host": tgt,
                        "addr": aaaa.get(tgt.lower(), src[inst]), "from": src[inst], "txt": txt.get(inst, [])})
    return out
