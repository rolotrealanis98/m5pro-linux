# SPDX-License-Identifier: MIT
"""AWDL session control on the J716s (N1 firmware AWDL), two backends with the same interface:

- `kernel`: the centauri generic netlink family `centauri_awdl` (KERNEL-API.md v1): START/STOP/GET_STATE/GET_PEERS;
  the kernel builds the airdrop-13 start set, keeps its sync parent (hysteresis) and the peers' static neighbours.
- `probe`: today's path (airdrop-13): module parameters + aci-probe.py configure/start/template through the debugfs
  ACI probe, the sync pin (debugfs "sync MAC") and static neighbours done here.

`select_backend()` picks `kernel` when the family resolves, else `probe` when the probe parameters exist, else None.
"""
import glob
import logging
import os
import re
import socket
import struct
import subprocess
import time
from collections import Counter

from . import mdns

log = logging.getLogger("airdrop.awdl")

PARAMS = "/sys/module/apple_centauri_t6050/parameters"


class AwdlError(RuntimeError):
    pass


def _write(path, value):
    with open(path, "w") as f:
        f.write(str(value))


def _sh(cmd, timeout=20, env=None, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise AwdlError(f"{' '.join(cmd)}: rc {r.returncode}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r


def iface_exists(iface):
    return os.path.exists(f"/sys/class/net/{iface}")


def bring_up(iface, timeout=6.0):
    """EUI-64 link-local, no DAD, admin up; wait for the fe80::<eui64> address."""
    for k, v in (("addr_gen_mode", 0), ("accept_dad", 0)):
        try:
            _write(f"/proc/sys/net/ipv6/conf/{iface}/{k}", v)
        except OSError as e:
            log.warning("sysctl %s.%s: %s", iface, k, e)
    _sh(["ip", "link", "set", iface, "up"])
    want = mdns.eui64_ll(mdns.iface_mac(iface))
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if mdns.iface_has_addr(iface, want):
            return mdns.eui64_str(mdns.iface_mac(iface))
        time.sleep(0.2)
    raise AwdlError(f"{iface} got no fe80::<eui64> address in {timeout:.0f} s (NetworkManager managing it?)")


def eui64_of(mac):
    return mdns.eui64_str(mac)


def mac_str(b):
    return ":".join(f"{x:02x}" for x in b)


# ---------------------------------------------------------------------------------------------------------- netlink

NETLINK_GENERIC = 16
GENL_ID_CTRL = 0x10
CTRL_CMD_GETFAMILY = 3
CTRL_ATTR_FAMILY_ID, CTRL_ATTR_FAMILY_NAME = 1, 2
NLM_F_REQUEST, NLM_F_ACK = 1, 4
NLMSG_ERROR, NLMSG_DONE = 2, 3

FAMILY = "centauri_awdl"
CMD_START, CMD_STOP, CMD_GET_STATE, CMD_GET_PEERS = 1, 2, 3, 4
CMD_SET_ROLE = 6                                        # v2 (airplay-21)
A_MAC, A_IFINDEX, A_IFNAME, A_RUNNING, A_REASON, A_MASTER, A_PARENT, A_SYNCED, A_CHANNEL, A_RINGS_FREE, A_PEERS = range(1, 12)
A_AIRPLAY, A_FOLLOW, A_SEQUENCE, A_DPS_FLAGS = range(12, 16)        # v2
DPS_FLAGS, DPS_AIRPLAY_SINK, DPS_AIRPLAY_SOLO = 0x8B03, 0x0040, 0x0400
P_MAC, P_AGE_MS, P_RSSI, P_FRAMES, P_MASTER, P_DISTANCE, P_LINK = range(1, 8)


def _nla(t, data):
    ln = 4 + len(data)
    return struct.pack("<HH", ln, t) + data + b"\0" * ((-ln) % 4)


def _attrs(buf):
    out, i = {}, 0
    while i + 4 <= len(buf):
        ln, t = struct.unpack_from("<HH", buf, i)
        if ln < 4:
            break
        out[t & 0x3FFF] = buf[i + 4:i + ln]
        i += (ln + 3) & ~3
    return out


class Genl:
    def __init__(self):
        self.s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_GENERIC)
        self.s.bind((0, 0))
        self.s.settimeout(30)
        self.seq = int(time.time()) & 0xFFFF

    def close(self):
        self.s.close()

    def request(self, family, cmd, attrs=b"", version=1):
        self.seq += 1
        payload = struct.pack("<BBH", cmd, version, 0) + attrs
        self.s.send(struct.pack("<IHHII", 16 + len(payload), family, NLM_F_REQUEST | NLM_F_ACK, self.seq, 0) + payload)
        reply = None
        while True:
            data = self.s.recv(65536)
            i = 0
            while i + 16 <= len(data):
                ln, typ, _fl, seq, _pid = struct.unpack_from("<IHHII", data, i)
                body = data[i + 16:i + ln]
                i += (ln + 3) & ~3
                if seq != self.seq:
                    continue
                if typ == NLMSG_ERROR:
                    err = struct.unpack_from("<i", body)[0]
                    if err:
                        raise OSError(-err, os.strerror(-err))
                    return reply
                if typ == NLMSG_DONE:
                    return reply
                reply = _attrs(body[4:])

    def family_id(self, name):
        a = self.request(GENL_ID_CTRL, CTRL_CMD_GETFAMILY, _nla(CTRL_ATTR_FAMILY_NAME, name.encode() + b"\0"))
        return struct.unpack("<H", a[CTRL_ATTR_FAMILY_ID][:2])[0]


def kernel_api_available():
    try:
        g = Genl()
    except OSError:
        return False
    try:
        g.family_id(FAMILY)
        return True
    except OSError:
        return False
    finally:
        g.close()


# ---------------------------------------------------------------------------------------------------------- backends

class KernelBackend:
    name = "kernel"
    does_neighbours = True
    does_sync = True

    def __init__(self, iface="awdl0", mac=None):
        self.iface, self.mac = iface, mac

    def _call(self, cmd, attrs=b""):
        g = Genl()
        try:
            fam = g.family_id(FAMILY)
            for attempt in range(5):
                try:
                    return g.request(fam, cmd, attrs) or {}
                except OSError as e:
                    if e.errno == 16 and attempt < 4:   # EBUSY: wlan0 scanning/connecting
                        time.sleep(1)
                        continue
                    raise AwdlError(f"centauri_awdl command {cmd}: {e.strerror}") from None
        finally:
            g.close()

    @staticmethod
    def _state(a):
        st = {"running": bool(a.get(A_RUNNING, b"\0")[0]) if A_RUNNING in a else False}
        if A_MAC in a:
            st["mac"] = mac_str(a[A_MAC])
        if A_IFNAME in a:
            st["ifname"] = a[A_IFNAME].rstrip(b"\0").decode()
        for k, n in ((A_MASTER, "master"), (A_PARENT, "parent")):
            if k in a:
                st[n] = mac_str(a[k])
        if A_SYNCED in a:
            st["synced"] = bool(a[A_SYNCED][0])
        if A_CHANNEL in a:
            st["channel"] = a[A_CHANNEL][0]
        if A_RINGS_FREE in a:
            st["rings_free"] = struct.unpack("<I", a[A_RINGS_FREE][:4])[0]
        if A_REASON in a:
            st["reason"] = a[A_REASON][0]
        if A_AIRPLAY in a:
            st["airplay"] = bool(a[A_AIRPLAY][0])
        if A_DPS_FLAGS in a:
            st["dps_flags"] = struct.unpack("<H", a[A_DPS_FLAGS][:2])[0]
        if A_FOLLOW in a:
            st["follow"] = mac_str(a[A_FOLLOW])
        if A_SEQUENCE in a:
            st["sequence"] = list(a[A_SEQUENCE])
        return st

    def start(self):
        attrs = _nla(A_MAC, bytes.fromhex(self.mac.replace(":", ""))) if self.mac else b""
        st = self._state(self._call(CMD_START, attrs))
        self.iface = st.get("ifname") or self.iface
        addr = bring_up(self.iface)
        log.info("AWDL up (kernel): %s %s %s", self.iface, st.get("mac"), addr)
        return addr

    def stop(self):
        try:
            self._call(CMD_STOP)
        except AwdlError as e:
            log.warning("stop: %s", e)

    def set_airplay(self, on):
        """AirPlay sink on the running AWDL (kernel API v2, SET_ROLE): our data path state says "AirPlay sink" (else a
        Mac or iPhone refuses to stream to us: "not an Apple TV") and the kernel follows the source's channel sequence
        while it streams. Raises AwdlError (EOPNOTSUPP etc.: an older kernel)."""
        st = self._state(self._call(CMD_SET_ROLE, _nla(A_AIRPLAY, bytes([1 if on else 0]))))
        log.info("AWDL AirPlay sink %s (data path state %s)", "on" if on else "off",
                 f"{st['dps_flags']:#06x}" if "dps_flags" in st else "?")
        return st

    def running(self):
        try:
            return self._state(self._call(CMD_GET_STATE)).get("running", False) and iface_exists(self.iface)
        except AwdlError:
            return False

    def status(self):
        try:
            return self._state(self._call(CMD_GET_STATE))
        except AwdlError as e:
            return {"error": str(e)}

    def peers(self):
        a = self._call(CMD_GET_PEERS)
        out = []
        for _idx, nested in sorted(_attrs(a.get(A_PEERS, b"")).items()):
            p = _attrs(nested)
            if P_MAC not in p:
                continue
            out.append({"mac": mac_str(p[P_MAC]),
                        "age_ms": struct.unpack("<I", p[P_AGE_MS][:4])[0] if P_AGE_MS in p else None,
                        "link": p[P_LINK][0] if P_LINK in p else None})
        return out

    def tick(self):
        pass


PEER_RE = re.compile(r"^peer ([0-9a-f:]{17}): (\d+) frames, last (\d+) ms ago")
SYNC_RE = re.compile(r"^\s+sync \d+ ms ago: master ([0-9a-f:]{17}) distance (\d+)")
OWN_SYNC_RE = re.compile(r"^sync: .* parent ([0-9a-f:]{17}) master ([0-9a-f:]{17})")
FORCED_RE = re.compile(r"^sync: parent forced to ([0-9a-f:]{17})")
RING_RE = re.compile(r"^tx ring (2[7-9]|3[0-3]) ([0-9a-f:]{17}):")


def probe_debugfs():
    """(phy name, debugfs dir) of the wiphy with the ACI probe (it is renumbered after an N1 restart)."""
    for d in sorted(glob.glob("/sys/kernel/debug/ieee80211/phy*/"), key=lambda p: int(re.sub(r"\D", "", p) or 0)):
        if os.path.exists(os.path.join(d, "aci")):
            return os.path.basename(d.rstrip("/")), d
    return None, None


def parse_probe_awdl(text):
    """The parts of debugfs "awdl" the daemon uses: peers (mac, age), their masters, our sync, bound rings."""
    peers, masters, own, forced, rings, started = [], [], None, None, set(), None
    cur = None
    for line in text.splitlines():
        if line.startswith("awdl="):
            m = re.search(r"started=(\d)", line)
            started = bool(m and m.group(1) == "1")
        m = PEER_RE.match(line)
        if m:
            cur = {"mac": m.group(1), "frames": int(m.group(2)), "age_ms": int(m.group(3)), "master": None}
            peers.append(cur)
            continue
        m = SYNC_RE.match(line)
        if m and cur is not None:
            cur["master"] = m.group(1)
            masters.append(m.group(1))
            continue
        m = OWN_SYNC_RE.match(line)
        if m:
            own = {"parent": m.group(1), "master": m.group(2)}
        m = FORCED_RE.match(line)
        if m:
            forced = m.group(1)
        m = RING_RE.match(line)
        if m:
            rings.add(int(m.group(1)))
    return {"peers": peers, "masters": masters, "own": own, "forced": forced, "rings_bound": len(rings),
            "started": started}


class ProbeBackend:
    """The airdrop-13 sequence. The sync pin keeps us on the tree's master (without it the election swapped our parent
    every 2-6 s and an /Ask stalled); static neighbours are done by the daemon (does_neighbours False)."""
    name = "probe"
    does_neighbours = False
    does_sync = False
    TEMPLATE = ["--psf", "minht", "--mif", "minht", "--dps", "mac"]

    def __init__(self, probe, iface="awdl0", mac="02:00:00:00:00:01", metric=65):
        self.probe, self.iface, self.mac, self.metric = probe, iface, mac, metric
        self.pinned = None
        self.last_pin = 0.0

    def _env(self):
        phy, _ = probe_debugfs()
        env = dict(os.environ)
        if phy:
            env["ACI_PHY"] = phy
        return env

    def _probe(self, *args, timeout=25):
        r = _sh(["python3", "-I", self.probe, *args], timeout=timeout, env=self._env(), check=False)
        out = (r.stdout + r.stderr).strip()
        if r.returncode != 0 or re.search(r"result -\d|firmware status [1-9]", out):
            raise AwdlError(f"aci-probe {args[0]}: rc {r.returncode}: {out[-400:]}")
        return out

    def _params(self, on):
        vals = [("aci_debug", 1), ("awdl", 3), ("awdl_rx_ring", 0), ("awdl_sync", 1), ("awdl_link_dps", 0),
                ("awdl_link_swap", 0), ("awdl_ring_ac", 0)] if on else \
               [("awdl", 0), ("awdl_sync", 0), ("aci_debug", 0)]
        for k, v in vals:
            p = f"{PARAMS}/{k}"
            if os.path.exists(p):
                _write(p, v)

    def _debugfs(self):
        _, d = probe_debugfs()
        if not d:
            return None
        try:
            with open(os.path.join(d, "awdl")) as f:
                return f.read()
        except OSError:
            return None

    def _cmd(self, line):
        _, d = probe_debugfs()
        if d:
            _write(os.path.join(d, "awdl"), line)

    def start(self):
        if not os.path.exists(self.probe):
            raise AwdlError(f"{self.probe} missing")
        txt = self._debugfs() or ""
        if iface_exists(self.iface) or "started=1" in txt:
            log.info("an AWDL session is already running: stopping it first")
            self.stop()
        self._params(True)
        try:
            self._probe("configure", self.mac)
            self._probe("start", "--full", "--seq", "default", "--mac", self.mac, "--metric", str(self.metric),
                        *self.TEMPLATE)
            if not iface_exists(self.iface):
                raise AwdlError(f"{self.iface} did not appear after start")
            addr = bring_up(self.iface)
            # the template again once the host election joined the peers' tree (election v2 then names that tree)
            time.sleep(4)
            self._probe("template", "--mac", self.mac, "--metric", str(self.metric), *self.TEMPLATE)
        except Exception:
            self.stop()
            raise
        self.pinned = None
        log.info("AWDL up (probe): %s %s %s", self.iface, self.mac, addr)
        return addr

    def stop(self):
        try:
            if iface_exists(self.iface) or "started=1" in (self._debugfs() or ""):
                self._probe("stop")
        except (AwdlError, subprocess.TimeoutExpired) as e:
            log.warning("probe stop: %s", e)
        try:
            self._params(False)
        except OSError as e:
            log.warning("parameters: %s", e)
        self.pinned = None

    def running(self):
        return iface_exists(self.iface)

    def set_airplay(self, on):
        """AirPlay sink flags in our data path state, through the probe's template (old kernels; no channel
        following there)."""
        flags = DPS_FLAGS | (DPS_AIRPLAY_SINK | DPS_AIRPLAY_SOLO if on else 0)
        self._probe("template", "--mac", self.mac, "--metric", str(self.metric), *self.TEMPLATE,
                    "--dps-flags", f"{flags:#06x}")
        log.info("AWDL AirPlay sink %s (probe template, data path state %#06x)", "on" if on else "off", flags)
        return {"airplay": on, "dps_flags": flags}

    def status(self):
        txt = self._debugfs()
        if txt is None:
            return {"running": False}
        p = parse_probe_awdl(txt)
        return {"running": bool(p["started"]) and iface_exists(self.iface), "mac": self.mac,
                "master": (p["own"] or {}).get("master"), "parent": (p["own"] or {}).get("parent"),
                "pinned": p["forced"], "rings_free": 7 - p["rings_bound"], "peers": len(p["peers"])}

    def peers(self):
        txt = self._debugfs() or ""
        return [{"mac": p["mac"], "age_ms": p["age_ms"]} for p in parse_probe_awdl(txt)["peers"]]

    def tick(self):
        """Sync pin: follow the master most heard peers name, through a peer that is in that tree."""
        txt = self._debugfs()
        if not txt:
            return
        p = parse_probe_awdl(txt)
        fresh = [x for x in p["peers"] if x["age_ms"] < 3000 and x["master"]]
        if not fresh:
            return
        master = Counter(x["master"] for x in fresh).most_common(1)[0][0]
        if p["forced"] == master and self.pinned == master:
            return
        if time.monotonic() - self.last_pin < 5:
            return
        heard = {x["mac"] for x in fresh}
        target = master if master in heard else None
        if target is None:
            return      # the master itself is not heard: leave the election alone
        self._cmd(f"sync {target}")
        self.pinned, self.last_pin = target, time.monotonic()
        log.info("sync pinned to %s", target)


def select_backend(cfg):
    want = cfg.get("backend", "auto")
    iface = cfg.get("iface", "awdl0")
    if want in ("auto", "kernel") and kernel_api_available():
        return KernelBackend(iface, cfg.get("awdl_mac") or None)
    if want == "kernel":
        return None
    if want in ("auto", "probe") and os.path.exists(f"{PARAMS}/aci_debug") and os.path.exists(cfg["probe"]):
        return ProbeBackend(cfg["probe"], iface, cfg.get("awdl_mac") or "02:00:00:00:00:01")
    return None


class Neighbours:
    """Static fe80::<eui64(mac)> neighbours for peers heard in the last MAX_AGE s (Apple peers do not answer NS)."""

    def __init__(self, iface, max_age=120.0):
        self.iface, self.max_age, self.mine = iface, max_age, {}

    def update(self, peers):
        heard = {p["mac"]: eui64_of(p["mac"]) for p in peers if p.get("age_ms") is not None and p["age_ms"] <= self.max_age * 1000}
        for mac, ll in heard.items():
            if self.mine.get(mac) != ll:
                r = _sh(["ip", "-6", "neigh", "replace", ll, "lladdr", mac, "dev", self.iface, "nud", "permanent"], check=False)
                if r.returncode == 0:
                    self.mine[mac] = ll
                    log.debug("neighbour %s -> %s", ll, mac)
        for mac in [m for m in self.mine if m not in heard]:
            _sh(["ip", "-6", "neigh", "del", self.mine.pop(mac), "dev", self.iface], check=False)

    def clear(self):
        for ll in self.mine.values():
            _sh(["ip", "-6", "neigh", "del", ll, "dev", self.iface], check=False)
        self.mine.clear()
