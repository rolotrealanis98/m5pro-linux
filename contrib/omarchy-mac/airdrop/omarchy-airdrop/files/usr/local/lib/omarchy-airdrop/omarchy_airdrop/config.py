# SPDX-License-Identifier: MIT
"""Configuration (/etc/omarchy-airdrop.conf, KEY=VALUE lines) and fixed paths."""
import os
import pwd
import secrets

CONF = os.environ.get("OMARCHY_AIRDROP_CONF", "/etc/omarchy-airdrop.conf")
RUN_DIR = os.environ.get("OMARCHY_AIRDROP_RUN", "/run/omarchy-airdrop")
STATE_DIR = os.environ.get("OMARCHY_AIRDROP_STATE", "/var/lib/omarchy-airdrop")
LIB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOCKET = os.path.join(RUN_DIR, "control.sock")
STATE_FILE = os.path.join(RUN_DIR, "state.json")

DEFAULTS = {
    "name": "m5pro Linux",           # what Apple devices show
    "model": "MacBookPro",           # ReceiverModelName / SenderModelName (Apple devices pick the icon from it)
    "user": "",                      # owner: files land in their ~/Downloads; empty = the seat0 session's user
    "backend": "auto",               # auto | kernel | probe
    "iface": "awdl0",
    "wlan": "wlan0",
    "awdl_mac": "",                  # probe: 02:00:00:00:00:01 when empty; kernel: random per start when empty
    "probe": os.path.join(LIB_DIR, "aci-probe.py"),
    "port": "8771",
    "receive_minutes": "10",
    "ask_timeout": "60",
    "send_format": "dvzip",          # dvzip (as macOS 27) | cpio (gzip cpio, older senders)
    "contacts_country": "1",         # calling code for contacts' phone numbers written without one
    "capture_dir": "",               # if set: the first /Discover and /Ask bodies of each peer are saved there (tests)
    "log_level": "info",
    # AirPlay receiver (UxPlay; airplay-20)
    "airplay_name": "",              # what senders list; empty = name
    "airplay_awdl": "yes",           # answer its records on awdl0 (peer-to-peer: no shared network needed)
    "airplay_lan": "yes",            # UxPlay's own records on the LAN (avahi)
    "airplay_pin": "random",         # random (a code for each new sender, then remembered) | off | four digits
    "airplay_idle_minutes": "30",    # off after this long with no sender connected (0 = never)
    "airplay_ports": "7100,7000,7001",   # UxPlay -p: mirror data, RTSP (advertised), third; TCP and UDP
    "airplay_h265": "yes",           # offer HEVC (4K-capable senders use it: less data over AWDL)
    "airplay_videosink": "waylandsink",  # GStreamer sink for the window (autovideosink would pick X11's xvimagesink)
    "airplay_args": "",              # more UxPlay options (video decoder, sink, ...), split on spaces
    "uxplay": "uxplay",
}


def load(path=CONF):
    cfg = dict(DEFAULTS)
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                cfg[k.strip().lower()] = v
    except FileNotFoundError:
        pass
    return cfg


def owner(cfg):
    """pwd entry of the owner: the configured user, else the user of the active seat0 session, else uid 1000+."""
    name = cfg.get("user") or ""
    if name and not name.startswith("@"):
        try:
            return pwd.getpwnam(name)
        except KeyError:
            pass
    try:
        import subprocess
        out = subprocess.run(["loginctl", "list-sessions", "--no-legend"], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            f = line.split()
            if len(f) >= 4 and f[3] == "seat0":
                return pwd.getpwuid(int(f[1]))
    except (OSError, ValueError, KeyError):
        pass
    for p in sorted(pwd.getpwall(), key=lambda p: p.pw_uid):
        if 1000 <= p.pw_uid < 60000:
            return p
    return None


def instance_id():
    """Our _airdrop._tcp instance: 12 hex digits, kept across restarts."""
    path = os.path.join(STATE_DIR, "instance")
    try:
        with open(path) as f:
            v = f.read().strip()
            if len(v) == 12:
                return v
    except OSError:
        pass
    v = secrets.token_hex(6)
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    with open(path, "w") as f:
        f.write(v + "\n")
    return v


def tls_files():
    """Self-signed certificate (Everyone mode accepts any), made once with openssl."""
    import subprocess
    cert, key = os.path.join(STATE_DIR, "cert.pem"), os.path.join(STATE_DIR, "key.pem")
    if not (os.path.exists(cert) and os.path.exists(key)):
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-sha256",
                        "-subj", f"/CN={instance_id()}", "-keyout", key, "-out", cert],
                       check=True, capture_output=True, timeout=60)
        os.chmod(key, 0o600)
    return cert, key
