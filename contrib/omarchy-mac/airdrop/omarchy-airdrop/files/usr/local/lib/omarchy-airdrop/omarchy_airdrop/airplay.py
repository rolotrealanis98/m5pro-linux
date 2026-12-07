# SPDX-License-Identifier: MIT
"""AirPlay receiver: UxPlay (the AirPlay mirroring and audio server, GPLv3, run as a separate program, never linked)
plus our own mDNS records for it on awdl0, so Apple senders find this Mac peer-to-peer, as they find an Apple TV
that is not on their network.

How Apple senders find a peer-to-peer receiver (airplay-20, macOS 27.3 Mac Studio as sender and observer):
- When the AirPlay picker (Control Center > Screen Mirroring, the AirPlay audio menu, an iPhone's AirPlay button) is
  open, the sender's AirPlay browser runs in "Detailed" mode: it advertises BLE "AirPlay Source" (Apple 0x4C type 0x0A,
  flags 0x13 = ActivateNAN | ActivateAWDLNormal | HasAuthTag, plus a 3-byte auth tag), and browses _airplay._tcp and
  _raop._tcp on every interface including AWDL, _airplay-p2p._tcp on awdl0, and _airplay._tcp over Wi-Fi Aware (NAN).
- Receivers that keep AWDL up (Apple TV: "FullAWDL") simply have their normal _airplay._tcp and _raop._tcp records
  answered on awdl0: the sender builds an endpoint from them. That is what we do. (Macs as receivers advertise a
  short _airplay-p2p._tcp record on AWDL only while a BLE AirPlay Source is nearby: "PartialAWDL".)
- No BLE advert is needed from the receiver for this; its BLE "AirPlay Target" advert (type 0x09: flags, config seed,
  IPv4 address, port) is for infrastructure discovery and is ignored across networks ("NAT present").

What UxPlay gives us: GET /info?txtAirPlay&txtRAOP (no CSeq, as in the BLE discovery protocol) returns its exact TXT
records, so the awdl0 records match the LAN ones byte for byte whatever its version or options. It listens on :: (IPv6,
link-local with the zone id), which is what an AWDL peer connects to.
"""
import hashlib
import logging
import os
import plistlib
import re
import shutil
import signal
import socket
import subprocess
import threading
import time

log = logging.getLogger("airdrop.airplay")

AIRPLAY_STYPE = "_airplay._tcp.local"
RAOP_STYPE = "_raop._tcp.local"
SESSION_KEYS = ("WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                "HYPRLAND_INSTANCE_SIGNATURE", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "LANG", "LC_ALL")


class AirPlayError(RuntimeError):
    pass


def device_mac(instance):
    """A stable, locally administered unicast MAC for UxPlay's -m (its AirPlay device id) from our instance id."""
    b = bytearray(hashlib.sha256(("airplay:" + instance).encode()).digest()[:6])
    b[0] = (b[0] & 0xFC) | 0x02
    return ":".join(f"{x:02x}" for x in b)


def parse_ports(text):
    """'7100,7000,7001' -> (mirror data, RTSP, third) as UxPlay's -p n1,n2,n3 (the RTSP one is what is advertised)."""
    p = [int(x) for x in str(text).replace(" ", "").split(",") if x]
    if len(p) == 1:
        p = [p[0], p[0] + 1, p[0] + 2]
    if len(p) != 3 or not all(1024 < x < 65536 for x in p) or len(set(p)) != 3:
        raise ValueError(f"airplay_ports {text!r}: three distinct ports 1025-65535, e.g. 7100,7000,7001")
    return tuple(p)


def yes(v):
    return str(v).strip().lower() in ("1", "yes", "true", "on")


def session_env(pw):
    """The desktop session's environment for UxPlay (Wayland window, PipeWire sound): from the user manager
    (Omarchy's session exports WAYLAND_DISPLAY etc. into it), else the usual runtime-dir guesses."""
    env = {"HOME": pw.pw_dir, "USER": pw.pw_name, "LOGNAME": pw.pw_name, "PATH": "/usr/local/bin:/usr/bin:/bin",
           "LANG": "C.UTF-8", "XDG_RUNTIME_DIR": f"/run/user/{pw.pw_uid}"}
    try:
        out = subprocess.run(["systemctl", "--user", "-M", f"{pw.pw_name}@", "show-environment"],
                             capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            k, _, v = line.partition("=")
            if k in SESSION_KEYS and v:
                env[k] = v
    except (OSError, subprocess.TimeoutExpired):
        pass
    rt = env["XDG_RUNTIME_DIR"]
    if "WAYLAND_DISPLAY" not in env:
        try:
            socks = sorted(n for n in os.listdir(rt) if re.fullmatch(r"wayland-\d+", n))
            if socks:
                env["WAYLAND_DISPLAY"] = socks[0]
        except OSError:
            pass
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={rt}/bus")
    return env


def uxplay_argv(cfg, name, mac, pin, lan, home):
    """UxPlay's command line. PIN: None (no code), "random" (a new 4-digit code shown when a new sender pairs;
    senders that paired once are remembered in the register file), or 4 digits."""
    mirror, rtsp, third = parse_ports(cfg.get("airplay_ports") or "7100,7000,7001")
    state = os.path.join(home, ".config", "omarchy-airdrop")
    argv = [cfg.get("uxplay") or "uxplay", "-n", name, "-nh", "-m", mac,
            "-p", "tcp", f"{mirror},{rtsp},{third}", "-p", "udp", f"{mirror},{rtsp},{third}",
            "-key", os.path.join(state, "airplay.pem"), "-nohold"]
    if pin:
        argv += ["-pin"] + ([] if pin == "random" else [pin])
        argv += ["-reg", os.path.join(state, "airplay.register")]
    if yes(cfg.get("airplay_h265", "yes")):
        argv += ["-h265"]
    if cfg.get("airplay_videosink"):
        # waylandsink: a native Wayland window (class "uxplay" in Hyprland); the decoder is decodebin's pick, which on
        # the J716s is v4l2slh264dec/v4l2slh265dec (the AVD, rank primary+1)
        argv += ["-vs", cfg["airplay_videosink"]]
    if not lan:
        # no LAN records: UxPlay's avahi registration is made to fail (no system bus), and -ble makes UxPlay carry on
        # without it (it only writes our port to that file); the awdl0 records are ours
        argv += ["-ble", os.path.join(state, "airplay.ble")]
    extra = (cfg.get("airplay_args") or "").split()
    return argv + extra


def info_txt(port, host="127.0.0.1", timeout=3.0):
    """UxPlay's own TXT records: (airplay items, raop items) from GET /info?txtAirPlay&txtRAOP."""
    with socket.create_connection((host, port), timeout=timeout) as s:
        s.sendall(b"GET /info?txtAirPlay&txtRAOP RTSP/1.0\r\nUser-Agent: AirPlay/795.11\r\n\r\n")
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = s.recv(4096)
            if not d:
                raise AirPlayError("UxPlay closed the /info connection")
            buf += d
        head, _, body = buf.partition(b"\r\n\r\n")
        if not head.startswith(b"RTSP/1.0 200"):
            raise AirPlayError(f"/info: {head.splitlines()[0].decode(errors='replace')}")
        m = re.search(rb"(?im)^content-length:\s*(\d+)", head)
        n = int(m.group(1)) if m else 0
        while len(body) < n:
            d = s.recv(65536)
            if not d:
                break
            body += d
    p = plistlib.loads(body[:n])
    ap, ra = p.get("txtAirPlay"), p.get("txtRAOP")
    if not isinstance(ap, bytes) or not isinstance(ra, bytes):
        raise AirPlayError("/info has no txtAirPlay/txtRAOP (UxPlay too old?)")
    from . import mdns
    return mdns.txt_items(ap), mdns.txt_items(ra)


def services(name, deviceid, port, txt_airplay, txt_raop):
    """The two DNS-SD instances UxPlay registers on the LAN: NAME._airplay._tcp, DEVICEID@NAME._raop._tcp."""
    from . import mdns
    return [mdns.Service(name, AIRPLAY_STYPE, port, txt_airplay),
            mdns.Service(deviceid.replace(":", "").upper() + "@" + name, RAOP_STYPE, port, txt_raop)]


# ------------------------------------------------------------------------------------------------ UxPlay's output
RE_REQUEST = re.compile(r"connection request from (?P<name>.*) \((?P<model>[^()]*)\) with deviceID = (?P<id>\S+)")
RE_PIN = re.compile(r'CLIENT MUST NOW ENTER PIN = "(?P<pin>\d{4})"')
RE_ACCEPT = re.compile(r"Accepted (?P<fam>IPv[46]) client on socket (?P<fd>\d+), port (?P<port>\d+)")
RE_CLOSED = re.compile(r"Connection closed on socket (?P<fd>\d+)")
RE_LOST = re.compile(r"lost connection with client")


def parse_line(line):
    """An event dict for the UxPlay output lines we act on, else None."""
    m = RE_REQUEST.search(line)
    if m:
        return {"type": "request", "name": m["name"].strip(), "model": m["model"].strip(), "deviceid": m["id"]}
    m = RE_PIN.search(line)
    if m:
        return {"type": "pin", "pin": m["pin"]}
    m = RE_ACCEPT.search(line)
    if m:
        return {"type": "accept", "family": m["fam"], "port": int(m["port"])}
    m = RE_CLOSED.search(line)
    if m:
        return {"type": "closed"}
    if RE_LOST.search(line):
        return {"type": "lost"}
    return None


def peers(port, ss_output=None):
    """Senders connected to UxPlay's RTSP PORT: [{"addr", "iface", "via": "awdl"|"lan"}] from `ss` (the link-local
    zone is on the local address: `[fe80::a]%awdl0:7000 [fe80::b]:51994`), loopback left out."""
    if ss_output is None:
        try:
            ss_output = subprocess.run(["ss", "-tnH", "state", "established", f"( sport = :{port} )"],
                                       capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return []
    out = []
    for line in ss_output.splitlines():
        f = line.split()
        if len(f) < 4:
            continue
        peer, local = f[-1], f[-2]
        host = peer.rsplit(":", 1)[0].strip("[]")
        if host.startswith("::ffff:"):
            host = host[7:]
        addr, _, iface = host.partition("%")
        addr = addr.strip("[]")
        if not iface and "%" in local:          # ss puts the link-local zone on the local side only
            iface = local.rsplit(":", 1)[0].partition("%")[2]
        if addr in ("::1", "127.0.0.1") or addr.startswith("127."):
            continue
        out.append({"addr": addr, "iface": iface or None, "via": "awdl" if iface.startswith("awdl") else "lan"})
    uniq = {}
    for p in out:
        uniq.setdefault((p["addr"], p["iface"]), p)
    return list(uniq.values())


class UxPlay:
    """UxPlay as the desktop user, in their session (window on their display, sound through their PipeWire).
    Output lines go to our log and through parse_line() to ON_EVENT; ON_EXIT(code) when it ends on its own."""

    def __init__(self, argv, pw, env, on_event, on_exit):
        self.argv, self.pw, self.env = argv, pw, env
        self.on_event, self.on_exit = on_event, on_exit
        self.proc = None
        self.stopping = False
        self.tail = []

    def start(self):
        exe = shutil.which(self.argv[0], path=self.env.get("PATH")) or self.argv[0]
        if not os.path.exists(exe):
            raise AirPlayError(f"{self.argv[0]} is not installed (contrib/omarchy-mac/airdrop/omarchy-airdrop/"
                               f"install-uxplay.sh)")
        os.makedirs(os.path.join(self.pw.pw_dir, ".config", "omarchy-airdrop"), exist_ok=True)
        try:
            os.chown(os.path.join(self.pw.pw_dir, ".config", "omarchy-airdrop"), self.pw.pw_uid, self.pw.pw_gid)
        except OSError:
            pass
        self.stopping = False
        # UxPlay prints with stdio: line-buffer it, or its lines (the pairing code!) sit in a pipe buffer
        stdbuf = shutil.which("stdbuf", path=self.env.get("PATH"))
        self.proc = subprocess.Popen(([stdbuf, "-oL", "-eL"] if stdbuf else []) + [exe] + self.argv[1:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, user=self.pw.pw_uid, group=self.pw.pw_gid,
                                     extra_groups=os.getgrouplist(self.pw.pw_name, self.pw.pw_gid),
                                     cwd=self.pw.pw_dir, env=self.env, start_new_session=True)
        log.info("UxPlay started (pid %d): %s", self.proc.pid, " ".join(self.argv))
        threading.Thread(target=self._read, args=(self.proc,), name="uxplay-out", daemon=True).start()

    def _read(self, proc):
        for raw in proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line.strip():
                continue
            self.tail = (self.tail + [line])[-20:]
            log.debug("uxplay: %s", line)
            ev = parse_line(line)
            if ev:
                if ev["type"] in ("request", "pin", "lost"):
                    log.info("uxplay: %s", line.strip())
                try:
                    self.on_event(ev)
                except Exception as e:      # never let a callback kill the reader
                    log.warning("airplay event %s: %s", ev, e)
        code = proc.wait()
        if not self.stopping:
            log.warning("UxPlay exited (%s): %s", code, " | ".join(self.tail[-5:]))
            self.on_exit(code)

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self, timeout=5.0):
        self.stopping = True
        p = self.proc
        if p is None or p.poll() is not None:
            return
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            p.terminate()
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
            p.wait(2)
        log.info("UxPlay stopped")


def wait_for_info(port, alive, timeout=10.0):
    """UxPlay's TXT records once its server answers (it opens the port a moment after starting)."""
    end, err = time.monotonic() + timeout, None
    while time.monotonic() < end:
        if not alive():
            raise AirPlayError("UxPlay exited at start")
        for host in ("127.0.0.1", "::1"):
            try:
                return info_txt(port, host)
            except (OSError, AirPlayError, plistlib.InvalidFileException, ValueError) as e:
                err = e
        time.sleep(0.3)
    raise AirPlayError(f"UxPlay did not answer /info on port {port}: {err}")

