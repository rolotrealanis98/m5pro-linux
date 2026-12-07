# SPDX-License-Identifier: MIT
"""omarchy-airdrop-agent: the desktop side (systemd user service). Subscribes to the daemon's events and shows them
with the notification daemon (mako on Omarchy):

- an incoming /Ask: "AirDrop: <sender> wants to send <files>", click (default action) = Accept, right-click
  (dismiss) = Decline; the "Accept"/"Decline" actions also show in `makoctl menu`. No answer in 60 s: the daemon
  declines. Another UI may answer first, or the sender may cancel or lose its connection (DAEMON-API.md ask_closed):
  then this notification is dismissed.
- received files: "Received X from Y", click opens ~/Downloads in Files (Folio);
- receive window on/off, failed transfers;
- AirPlay receiver on/off and the code a new sender must type ("AirPlay code 1234");
- a sender starting to mirror: "<sender> is mirroring to this Mac", with a Stop action that turns the receiver off;
  it stays while the sender streams and is taken down when the stream ends (once per sender and stream: UxPlay
  reports a connection request for each of a sender's connections).
"""
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time

from . import cli, config

log = logging.getLogger("airdrop.agent")
AIRPLAY_CLIENT_SAME = 10    # s: a sender's connection requests this close together belong to one stream


def fmt_files(files):
    names = [f["name"] if isinstance(f, dict) else f for f in files]
    if len(names) <= 2:
        return " and ".join(f"“{n}”" for n in names)
    return f"“{names[0]}” and {len(names) - 1} more"


class Agent:
    def __init__(self):
        self.notes = {}          # ask id -> notification id
        self.closed = set()      # ask ids whose ask_closed came before their notification id was known
        self.lock = threading.Lock()
        self.mode = None
        self.airplay = None
        self.mirroring = {}      # AirPlay sender device id -> [its "is mirroring" notification id ("" until known), when]
        self.ap_status = None

    def notify(self, summary, body, actions=(), timeout=None, urgency="normal", wait=False, icon="folder-download"):
        cmd = ["notify-send", "-a", "AirDrop", "-u", urgency, "-i", icon, "-p"]
        if timeout is not None:                 # 0: stays until closed (CloseNotification)
            cmd += ["-t", str(int(timeout * 1000))]
        for name, label in actions:
            cmd += ["-A", f"{name}={label}"]
        cmd += [summary, body]
        if not actions and not wait:
            subprocess.run(cmd, capture_output=True, timeout=10)
            return None
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def on_ask(self, ask):
        files = fmt_files(ask["files"])
        left = max(5, int(ask["expires"] - time.time()))
        who = ask["sender"] + (f" ({ask['contact']})" if ask.get("contact") else "")
        body = (f"{who} wants to send {files} ({cli.size(ask['bytes'])}).\n"
                f"Click to accept, right-click to decline.")
        p = self.notify("AirDrop", body, [("default", "Accept"), ("decline", "Decline")], timeout=left,
                        urgency="critical", icon="document-send")
        nid = p.stdout.readline().strip()
        with self.lock:
            closed = ask["id"] in self.closed
            self.closed.discard(ask["id"])
            if not closed:
                self.notes[ask["id"]] = nid
        if closed:              # the sender cancelled while the notification was being shown
            self.dismiss(nid)
            p.wait()
            return
        action = p.stdout.readline().strip()
        p.wait()
        with self.lock:
            still_mine = self.notes.pop(ask["id"], None) is not None
        if not still_mine:
            return          # answered elsewhere; we dismissed it
        accept = action in ("default", "accept")
        try:
            r = cli.call({"cmd": "answer", "id": ask["id"], "accept": accept})
            log.info("ask %s: %s (%s)", ask["id"], "accept" if accept else "decline", r)
        except cli.NoDaemon:
            pass

    def dismiss(self, nid):
        if nid:
            # The spec's CloseNotification works with any notification server (Omarchy's shell, mako, ...)
            cmd = ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                   "--object-path", "/org/freedesktop/Notifications",
                   "--method", "org.freedesktop.Notifications.CloseNotification", str(nid)]
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=5)
                if getattr(r, "returncode", 0):
                    log.warning("dismissing notification %s: %s", nid, r.stderr.decode(errors="replace").strip())
            except (OSError, subprocess.TimeoutExpired) as e:
                log.warning("dismissing notification %s: %s", nid, e)

    def on_ask_closed(self, ask_id, result):
        """Answered (here or elsewhere), timed out, or the sender cancelled: take the prompt down."""
        with self.lock:
            nid = self.notes.pop(ask_id, None)
            if nid is None:
                if len(self.closed) > 50:
                    self.closed.clear()
                self.closed.add(ask_id)         # on_ask has not registered its notification yet
        self.dismiss(nid)

    def on_received(self, t):
        if t["state"] == "done":
            names = [os.path.basename(p) for p in t["saved"]] or t["files"]
            p = self.notify("AirDrop", f"Received {fmt_files(names)} from {t['peer']}",
                            [("default", "Show in Files")], timeout=15)

            def opener():
                if p.stdout.readline() and p.stdout.readline().strip() == "default":
                    folder = os.path.dirname(t["saved"][0]) if t["saved"] else os.path.expanduser("~/Downloads")
                    subprocess.Popen(["setsid", "uwsm-app", "--", "folio", folder], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                p.wait()
            threading.Thread(target=opener, daemon=True).start()
        else:
            self.notify("AirDrop: receive failed", f"{fmt_files(t['files'])} from {t['peer']}: {t.get('error')}",
                        urgency="critical")

    def on_state(self, st):
        mode = st["mode"]
        if self.mode is not None and mode != self.mode:
            if mode == "receive":
                mins = max(1, round((st["receive_until"] - time.time()) / 60)) if st.get("receive_until") else 10
                who = "contacts only" if st.get("receive_from") == "contacts" else "Everyone"
                self.notify("AirDrop", f"Receiving for {mins} minutes as “{st['name']}” ({who}).")
            else:
                self.notify("AirDrop", "Receiving is off" + (f": {st['error']}" if st.get("error") else ""))
        self.mode = mode

    def end_mirroring_notes(self):
        with self.lock:
            nids = [n for n, _ in self.mirroring.values() if n]
            self.mirroring.clear()
        for nid in nids:
            self.dismiss(nid)

    def on_airplay_state(self, ap):
        mode = (ap or {}).get("mode")
        status = (ap or {}).get("status")
        if self.ap_status == "streaming" and status != "streaming":
            self.end_mirroring_notes()          # the stream ended: its Stop note goes
        self.ap_status = status
        if self.airplay is not None and mode != self.airplay:
            if mode == "on":
                where = "peer-to-peer and LAN" if ap.get("awdl") and ap.get("lan") else (
                    "peer-to-peer" if ap.get("awdl") else "LAN only")
                self.notify("AirPlay", f"Receiving as “{ap['name']}” ({where}): Screen Mirroring or AirPlay on an "
                            f"iPhone or Mac." + (f"\n{ap['error']}" if ap.get("error") else ""), icon="video-display")
            else:
                self.end_mirroring_notes()
                self.notify("AirPlay", "Receiver off" + (f": {ap['error']}" if ap.get("error") else ""),
                            icon="video-display")
        self.airplay = mode

    def on_airplay_pin(self, ev):
        who = (ev.get("client") or {}).get("name") or "The sender"
        left = max(10, int(ev.get("until", time.time() + 60) - time.time()))
        self.notify("AirPlay code", f"{who} asks for a code: enter {ev['pin']}", timeout=left, urgency="critical",
                    icon="video-display")

    def on_airplay_client(self, ev):
        client = ev.get("client") or {}
        key = client.get("deviceid") or client.get("name") or "?"
        now = time.time()
        with self.lock:
            old = self.mirroring.get(key)
            if old and (self.ap_status == "streaming" or now - old[1] < AIRPLAY_CLIENT_SAME):
                return              # the same stream's next connection
            self.mirroring[key] = ["", now]
        if old and old[0]:
            self.dismiss(old[0])    # a connection that never streamed left its note: replace it
        who = client.get("name") or "A sender"
        # critical: Omarchy's shell lets normal notes expire even with timeout 0, and the Stop must stay reachable
        p = self.notify("AirPlay", f"“{who}” is mirroring to this Mac.", [("stop", "Stop")], timeout=0,
                        urgency="critical", icon="video-display")

        def waiter():
            nid = p.stdout.readline().strip()
            with self.lock:
                if self.mirroring.get(key, [None, None])[1] == now:
                    self.mirroring[key][0] = nid
                    nid = None
            if nid:                             # the stream ended before the note was up
                self.dismiss(nid)
            if p.stdout.readline().strip() == "stop":
                try:
                    cli.call({"cmd": "airplay", "on": False})
                    log.info("AirPlay stopped from the %r notification", who)
                except cli.NoDaemon:
                    pass
            p.wait()
        threading.Thread(target=waiter, daemon=True).start()

    def run(self):
        while True:
            try:
                s = cli.connect()
            except cli.NoDaemon:
                time.sleep(5)
                continue
            try:
                s.sendall(b'{"cmd": "subscribe"}\n')
                log.info("subscribed")
                for line in s.makefile("rb"):
                    ev = json.loads(line)
                    kind = ev.get("event")
                    if kind == "state":
                        self.on_state(ev["state"])
                        self.on_airplay_state(ev["state"].get("airplay"))
                    elif kind == "airplay_pin":
                        self.on_airplay_pin(ev)
                    elif kind == "airplay_client":
                        self.on_airplay_client(ev)
                    elif kind == "ask":
                        threading.Thread(target=self.on_ask, args=(ev["ask"],), daemon=True).start()
                    elif kind == "ask_closed":
                        self.on_ask_closed(ev["id"], ev["result"])
                    elif kind == "received":
                        self.on_received(ev["transfer"])
            except (OSError, ValueError) as e:
                log.warning("daemon connection: %s", e)
            finally:
                s.close()
            time.sleep(2)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    Agent().run()


if __name__ == "__main__":
    main()
