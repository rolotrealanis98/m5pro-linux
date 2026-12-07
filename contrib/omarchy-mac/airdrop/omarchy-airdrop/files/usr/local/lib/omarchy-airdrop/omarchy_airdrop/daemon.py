# SPDX-License-Identifier: MIT
"""omarchy-airdropd: the root service. Owns AWDL, the mDNS responder, the BLE trigger, the receiver and the sender,
and the AirPlay receiver (UxPlay run as the desktop user, its records answered on awdl0); serves the control socket
and the state file (DAEMON-API.md).

AWDL runs only while something needs it: the receive window, a scan, a send, the AirPlay receiver. Everything stops
on suspend (the sleep unit calls `suspend`), on lid close, and when Wi-Fi (wlan0) goes down.
"""
import json
import logging
import os
import pwd
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

from . import airplay, archive, awdl, ble, config, contacts, mdns, receiver, sender

log = logging.getLogger("airdrop")

UPLOAD_GRACE = 60      # seconds an accepted upload in flight may go on after the receive window ends
AIRPLAY_RESTARTS = 3   # UxPlay exits on its own more than this within a minute: AirPlay off with an error
AIRPLAY_LINGER = 1.0   # s AWDL stays up after UxPlay stops while a sender was connected, so its FIN/RST reach the
                       # sender (else a Mac only notices after ~30 s of keepalives, airplay-22)

PACK = ("import sys; sys.path.insert(0, %r); from omarchy_airdrop.archive import _main; sys.exit(_main(sys.argv[1:]))"
        % config.LIB_DIR)


class Daemon:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.awdl_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.subs = []
        self.holders = set()
        self.ble_users = 0
        self.backend = None
        self.rx = None
        self.draining = None      # a stopped Receiver whose uploads in flight may still finish (UPLOAD_GRACE)
        self.responder = None
        self.neigh = None
        self.instance = config.instance_id()
        self.cert, self.key = config.tls_files()
        self.ctx = sender._ctx(self.cert, self.key)
        self.stop_ops = threading.Event()
        self.transfers = []
        self.asks_closed = set()
        self.gate = contacts.Gate(lambda: self.owner(), cfg.get("contacts_country") or "1")
        self.refused_peers = set()
        self.state = {"version": 1, "mode": "off", "receive_until": None, "receive_from": None, "awdl": "down",
                      "backend": "none", "busy": None, "name": cfg["name"], "contacts_only": "receive-only",
                      "contacts": None, "contacts_refused": 0, "error": None,
                      "pending_asks": [], "transfers": [], "rings_free": None, "devices": [],
                      "devices_updated": None, "airplay": self.airplay_off_state(), "updated": time.time()}
        self.active = {}          # transfer id -> cancel callable
        self.airplay_lock = threading.RLock()
        self.uxplay = None
        self.ap_responder = None
        self.ap_exits = []
        try:
            self.contacts_info()
        except (ValueError, OSError) as e:
            log.warning("contacts: %s", e)
        self.publish()

    # ------------------------------------------------------------------------------------------------ state / events
    def publish(self):
        with self.lock:
            self.state["updated"] = time.time()
            self.state["pending_asks"] = [s.to_json() for s in self.rx.pending()] if self.rx else []
            self.state["transfers"] = self.transfers[:10]
            data = json.dumps(self.state, indent=1)
            tmp = config.STATE_FILE + ".new"
            try:
                with open(tmp, "w") as f:
                    f.write(data + "\n")
                os.chmod(tmp, 0o644)
                os.replace(tmp, config.STATE_FILE)
            except OSError as e:
                log.warning("state file: %s", e)
            self.emit({"event": "state", "state": self.state})

    def emit(self, ev):
        line = (json.dumps(ev) + "\n").encode()
        with self.lock:
            for s in list(self.subs):
                try:
                    s.sendall(line)
                except OSError:
                    self.subs.remove(s)

    def set(self, **kw):
        with self.lock:
            self.state.update(kw)
        self.publish()

    def transfer(self, **kw):
        t = {"id": "T" + os.urandom(5).hex(), "direction": "in", "peer": None, "files": [], "bytes": 0,
             "state": "asking", "error": None, "saved": [], "started": time.time(), "finished": None}
        t.update(kw)
        with self.lock:
            self.transfers.insert(0, t)
            del self.transfers[20:]
        return t

    # ------------------------------------------------------------------------------------------------ AWDL
    def awdl_acquire(self, holder):
        with self.awdl_lock:
            self.holders.add(holder)
            if self.backend and self.backend.running():
                return
            self.backend = awdl.select_backend(self.cfg)
            if self.backend is None:
                self.holders.discard(holder)
                self.set(awdl="error", backend="none", error="no AWDL support on this kernel")
                raise awdl.AwdlError("no AWDL support on this kernel (no centauri_awdl family, no ACI probe)")
            self.set(awdl="starting", backend=self.backend.name, error=None)
            try:
                self.backend.start()
            except Exception as e:
                self.holders.discard(holder)
                self.set(awdl="error", error=f"AWDL start failed: {e}")
                raise
            self.neigh = None if self.backend.does_neighbours else awdl.Neighbours(self.backend.iface)
            self.set(awdl="up")

    def awdl_release(self, holder, force=False):
        with self.awdl_lock:
            self.holders.discard(holder)
            if force:
                self.holders.clear()
            if self.holders or self.backend is None or self.state["awdl"] == "down":
                return                                  # (suspend releases everything again: no second stop)
            self.set(awdl="stopping")
            if self.neigh:
                self.neigh.clear()
                self.neigh = None
            self.backend.stop()
            self.set(awdl="down", rings_free=None)

    def ble_on(self):
        with self.lock:
            self.ble_users += 1
            first = self.ble_users == 1
        if first:
            try:
                ble.start()
            except OSError as e:
                log.warning("BLE trigger: %s (receivers may not see us)", e)

    def ble_off(self):
        with self.lock:
            self.ble_users = max(0, self.ble_users - 1)
            last = self.ble_users == 0
        if last:
            ble.stop()

    # ------------------------------------------------------------------------------------------------ receive
    def contacts_info(self):
        """Load (or reload) the owner's imported contacts: {"count", "updated"}; ValueError when the file is unusable."""
        self.gate.load()
        info = self.gate.info()
        with self.lock:
            self.state["contacts"] = info
        return info

    def _gate_for(self, source):
        if source == "everyone":
            return None
        if source != "contacts":
            raise ValueError(f"receive from {source!r}: everyone | contacts")
        contacts.pinned_anchor()                     # RecordError if the pinned Apple certificates are missing/changed
        if not self.contacts_info()["count"]:
            raise ValueError("no contacts imported: omarchy-airdrop contacts import FILE.vcf")
        return self.gate.allow

    def receive_on(self, minutes, source="everyone"):
        minutes = max(1, min(60, int(minutes)))
        until = time.time() + minutes * 60
        gate = self._gate_for(source or "everyone")
        with self.lock:
            receiving = self.state["mode"] == "receive"
            changed = receiving and self.state["receive_from"] != source
            if receiving:
                if changed:
                    self.refused_peers.clear()
                    self.state["contacts_refused"] = 0
                self.state.update(receive_until=until, receive_from=source)
                if self.rx:
                    self.rx.gate = gate
        if receiving:
            if changed and self.responder:
                # senders remember a /Discover answer per instance: say goodbye and announce again so that they ask
                # again under the new filter (a sender turned away under "contacts" would not see us otherwise)
                self.responder.stop()
                self.responder = mdns.Responder(self.backend.iface, self.instance, "omarchy-" + self.instance[:6],
                                                int(self.cfg["port"]))
                self.responder.start()
            self.publish()
            return
        self.awdl_acquire("receive")
        try:
            iface = self.backend.iface
            self.rx = receiver.Receiver(self.cfg, iface, int(self.cfg["port"]), self.cert, self.key, self)
            self.rx.gate = gate
            self.rx.start()
            host = "omarchy-" + self.instance[:6]
            self.responder = mdns.Responder(iface, self.instance, host, int(self.cfg["port"]))
            self.responder.start()
        except Exception:
            self._receive_teardown()
            raise
        self.refused_peers.clear()
        self.set(mode="receive", receive_until=until, receive_from=source, contacts_refused=0, error=None)
        log.info("receive on for %d min (%s)", minutes, source)

    def _receive_teardown(self, graceful=False):
        """Stop the responder and the receiver. GRACEFUL (receive off, window over): an accepted upload in flight may
        finish, for at most UPLOAD_GRACE s, and keeps AWDL up meanwhile; otherwise (suspend, Wi-Fi down, AWDL gone,
        daemon stopping) every connection is cut now."""
        if self.responder:
            self.responder.stop()
            self.responder = None
        rx, self.rx = self.rx, None
        if rx:
            if rx.stop(UPLOAD_GRACE if graceful else 0) and graceful and rx.busy_now():
                with self.awdl_lock:                    # keep AWDL up for it ("receive" is released below)
                    if self.backend and self.backend.running():
                        self.holders.add("drain")
                self.draining = rx
                threading.Thread(target=self._drain, args=(rx,), name="receiver-drain", daemon=True).start()
            else:
                rx.drain(1.0)                           # asks send their 403; whatever is left is cut
        self.awdl_release("receive")

    def _drain(self, rx):
        try:
            clean = rx.drain(UPLOAD_GRACE)
            log.info("receive window closed: %s", "uploads finished" if clean else
                     f"upload cut after {UPLOAD_GRACE} s")
        finally:
            if self.draining is rx:
                self.draining = None
            with self.awdl_lock:
                held = "drain" in self.holders           # not after a suspend, which released everything
            if held:
                self.awdl_release("drain")

    def receive_off(self, why="requested", graceful=True):
        with self.lock:
            was = self.state["mode"] == "receive"
            self.state.update(mode="off", receive_until=None, receive_from=None)
        self._receive_teardown(graceful)
        self.publish()
        if was:
            log.info("receive off (%s)", why)

    # receiver hooks
    def owner(self):
        return config.owner(self.cfg)

    def discover(self, peer):
        log.info("/Discover from %s", peer)

    def refused(self, peer, kind, why):
        """Contacts Only turned a sender away (no answer to /Discover, 403 to /Ask): counted once per sender."""
        with self.lock:
            new = peer not in self.refused_peers
            self.refused_peers.add(peer)
            self.state["contacts_refused"] = len(self.refused_peers)
        if new:
            self.publish()

    def ask(self, slot):
        a = slot.ask
        t = self.transfer(direction="in", peer=a.sender, files=[f["name"] for f in a.files], bytes=a.bytes,
                          state="asking")
        slot.transfer = t
        self.emit({"event": "ask", "ask": slot.to_json()})
        self.publish()

    def ask_closed(self, slot):
        with self.lock:
            if slot.id in self.asks_closed:
                return
            self.asks_closed.add(slot.id)
            t = getattr(slot, "transfer", None)
            if t:
                t["state"] = {"accepted": "waiting", "cancelled": "cancelled"}.get(slot.result, "declined")
                if t["state"] != "waiting":
                    t["finished"] = time.time()
                if t["state"] == "cancelled":
                    t["error"] = "cancelled by the sender"
        self.emit({"event": "ask_closed", "id": slot.id, "result": slot.result})
        self.publish()

    def upload_progress(self, slot, got, total):
        t = getattr(slot, "transfer", None)
        if t is None:
            return
        t["state"] = "uploading"
        t["progress"] = {"sent": got, "total": total}
        now = time.monotonic()
        if now - getattr(slot, "_pub", 0) > 1:
            slot._pub = now
            self.emit({"event": "progress", "transfer": t["id"], "phase": "upload", "detail": "", "sent": got,
                       "total": total})
            self.publish()

    def received(self, slot, saved, nbytes, error):
        t = getattr(slot, "transfer", None) or self.transfer(direction="in", peer=slot.ask.sender)
        with self.lock:
            t.update(state="failed" if error else "done", error=error, saved=saved, finished=time.time())
            if not error:
                t["bytes"] = nbytes
        self.emit({"event": "received", "transfer": t})
        self.publish()

    # ------------------------------------------------------------------------------------------------ send / scan
    def devices(self, secs=12.0, emit=None):
        self.awdl_acquire("scan")
        self.ble_on()
        self.set(busy=self.state["busy"] or "scanning")

        def found(dev):
            ev = {"event": "device", "device": dev}
            self.emit(ev)
            if emit:
                emit(ev)
        try:
            devs = sender.find_devices(self.backend.iface, secs, self.ctx, own_instance=self.instance,
                                       stop=self.stop_ops, on_device=found)
            with self.lock:
                self.state.update(devices=devs, devices_updated=time.time())
            self.emit({"event": "scan_done", "devices": devs})
            return devs
        finally:
            self.ble_off()
            if self.state["busy"] == "scanning":
                self.set(busy=None)
            self.awdl_release("scan")

    def _as_user(self, uid, args, stdin=None):
        pw = pwd.getpwuid(uid)
        env = {"PATH": "/usr/bin:/bin", "HOME": pw.pw_dir, "LANG": "C.UTF-8"}
        return subprocess.Popen([sys.executable, "-I", "-c", PACK] + args, stdin=stdin, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, user=pw.pw_uid, group=pw.pw_gid,
                                extra_groups=os.getgrouplist(pw.pw_name, pw.pw_gid), cwd="/", env=env)

    def send(self, files, uid, to=None, secs=20.0, progress=None):
        """Scan the files as UID (its rights), find the device, Ask + Upload. Returns the transfer dict."""
        progress = progress or (lambda ev: None)
        p = self._as_user(uid, ["scan"] + files)
        out, err = p.communicate(timeout=120)
        try:
            scanned = json.loads(out)
        except ValueError:
            raise sender.SendError(f"cannot read the files: {err.decode()[-200:]}") from None
        if "error" in scanned:
            raise sender.SendError(scanned["error"])
        if not self.send_lock.acquire(timeout=1):
            raise sender.SendError("another send is running")
        t = self.transfer(direction="out", files=[i["name"] for i in scanned["items"]], bytes=scanned["bytes"],
                          state="asking")

        last = [0.0]

        def prog(phase, detail, sent=0, total=0):
            ev = {"event": "progress", "transfer": t["id"], "phase": phase, "detail": detail, "sent": sent,
                  "total": total}
            progress(ev)
            self.emit(ev)
            if total:
                t["progress"] = {"sent": sent, "total": total}
            if phase == "upload" and t["state"] == "waiting":
                t["state"] = "uploading"
            if time.monotonic() - last[0] > 1 or phase in ("done", "failed"):
                last[0] = time.monotonic()
                self.publish()

        try:
            self.awdl_acquire("send")
            self.ble_on()
            self.set(busy="sending")
            prog("discover", f"looking for {to or 'devices'}")
            # a device from the last scan: talk to that advertiser only (Apple devices rotate ids and addresses with
            # each AWDL restart, so this helps for a few minutes after a scan; otherwise every advertiser is asked)
            known = [x for x in self.state.get("devices") or [] if to and sender.matches(x, to)]
            only = {k for x in known for k in (x["id"], x["addr"])} or None
            devs = sender.find_devices(self.backend.iface, secs, self.ctx, own_instance=self.instance,
                                       stop=self.stop_ops, want=to, only=only)
            if not devs and only:
                devs = sender.find_devices(self.backend.iface, secs, self.ctx, own_instance=self.instance,
                                           stop=self.stop_ops, want=to)
            dev = sender.pick(devs, to)
            t["peer"] = dev["name"]
            self.publish()
            me = {"name": self.cfg["name"], "model": self.cfg["model"], "id": self.instance}
            packer = self._as_user(uid, ["pack"], stdin=subprocess.PIPE)
            packer.stdin.write(json.dumps({"members": scanned["members"]}).encode())
            packer.stdin.close()

            t["state"] = "waiting"
            cancel = threading.Event()
            self.active[t["id"]] = cancel
            try:
                sender.send(dev, scanned, sender.read_frames(packer.stdout), self.backend.iface, self.ctx, me, cancel=cancel,
                            progress=
                            lambda ph, d, s, tot: prog(ph, d, s, tot), fmt=self.cfg["send_format"])
            finally:
                self.active.pop(t["id"], None)
                packer.kill()
                packer.wait()
            t.update(state="done", finished=time.time())
            prog("done", f"sent to {dev['name']}", scanned["cpio_bytes"], scanned["cpio_bytes"])
        except sender.Cancelled as e:
            t.update(state="cancelled", error=str(e), finished=time.time())
            prog("failed", str(e))
        except sender.Declined as e:
            t.update(state="declined", error=str(e), finished=time.time())
            prog("failed", str(e))
        except Exception as e:
            t.update(state="failed", error=str(e), finished=time.time())
            prog("failed", str(e))
        finally:
            self.ble_off()
            self.set(busy=None)
            self.awdl_release("send")
            self.send_lock.release()
            self.publish()
        return t

    def cancel(self, tid):
        """Stop an outgoing transfer, or decline an incoming ask / abort its upload."""
        with self.lock:
            if tid is None:
                live = [t for t in self.transfers if not t["finished"]]
                if len(live) != 1:
                    return False, f"{len(live)} transfers in progress: give an id"
                tid = live[0]["id"]
        ev = self.active.get(tid)
        if ev:
            ev.set()
            return True, None
        for rx in (self.rx, self.draining):
            for slot in rx.all_slots() if rx else ():
                if getattr(slot, "transfer", {}).get("id") == tid or slot.id == tid:
                    return rx.cancel(slot)
        return False, "no such transfer in progress"

    def answer(self, ask_id, accept):
        if not self.rx:
            return False, "not receiving"
        if ask_id is None:
            pend = self.rx.pending()
            if len(pend) != 1:
                return False, f"{len(pend)} pending asks: give an id"
            ask_id = pend[0].id
        return self.rx.answer(ask_id, accept)

    # ------------------------------------------------------------------------------------------------ AirPlay
    def airplay_off_state(self, error=None):
        return {"mode": "off", "status": "off", "name": self.cfg.get("airplay_name") or self.cfg["name"],
                "awdl": False, "lan": airplay.yes(self.cfg.get("airplay_lan", "yes")), "port": None, "pin": None,
                "pin_until": None, "client": None, "peers": [], "since": None, "idle_minutes": None, "idle_until": None,
                "sink": False, "dps_flags": None, "error": error}

    def airplay_set(self, **kw):
        with self.lock:
            self.state["airplay"] = dict(self.state["airplay"], **kw)
        self.publish()

    def _airplay_pin(self):
        v = (self.cfg.get("airplay_pin") or "random").strip().lower()
        if v in ("", "no", "off", "none", "0"):
            return None
        if v in ("random", "auto", "yes", "on"):
            return "random"
        if re.fullmatch(r"\d{4}", v):
            return v
        raise ValueError(f"airplay_pin {v!r}: random | off | four digits")

    def _idle_minutes(self, minutes=None):
        m = self.cfg.get("airplay_idle_minutes", "30") if minutes is None else minutes
        return max(0, min(24 * 60, int(m)))

    def airplay_on(self, minutes=None):
        """Start the AirPlay receiver (or, when on, restart its idle timer). MINUTES: off after this long without a
        sender connected (0 = only when turned off)."""
        with self.airplay_lock:
            idle = self._idle_minutes(minutes)
            if self.uxplay and self.uxplay.alive() and self.state["airplay"]["mode"] == "on":
                self.airplay_set(idle_minutes=idle, idle_until=time.time() + idle * 60 if idle else None)
                return
            if self.uxplay or self.ap_responder:
                self.airplay_off("starting again")          # half-dead (UxPlay gone): clean up first
            pw = self.owner()
            if pw is None:
                raise ValueError("no desktop user (user= in /etc/omarchy-airdrop.conf)")
            name = self.cfg.get("airplay_name") or self.cfg["name"]
            lan = airplay.yes(self.cfg.get("airplay_lan", "yes"))
            want_awdl = airplay.yes(self.cfg.get("airplay_awdl", "yes"))
            if not lan and not want_awdl:
                raise ValueError("airplay_lan and airplay_awdl are both off")
            mac = airplay.device_mac(self.instance)
            ports = airplay.parse_ports(self.cfg.get("airplay_ports") or "7100,7000,7001")
            env = airplay.session_env(pw)
            if not lan:
                env["DBUS_SYSTEM_BUS_ADDRESS"] = "unix:path=/nonexistent"   # no avahi: no LAN records
            argv = airplay.uxplay_argv(self.cfg, name, mac, self._airplay_pin(), lan, pw.pw_dir)
            self.airplay_set(**dict(self.airplay_off_state(), mode="on", status="starting", port=ports[1],
                                    since=time.time()))
            ux = airplay.UxPlay(argv, pw, env, self._airplay_event, lambda code: self._airplay_exit(ux, code))
            try:
                ux.start()
                self.uxplay = ux
                txt_ap, txt_raop = airplay.wait_for_info(ports[1], ux.alive)
            except Exception as e:
                ux.stop()
                self.uxplay = None
                tail = " | ".join(ux.tail[-3:])
                self.airplay_set(**self.airplay_off_state(error=f"{e}" + (f" ({tail})" if tail else "")))
                raise
            awdl_ok, err = False, None
            if want_awdl:
                try:
                    self.awdl_acquire("airplay")
                    self._awdl_airplay(True)
                    host = "omarchy-ap-" + self.instance[:6]
                    self.ap_responder = mdns.Responder(self.backend.iface, host=host, name="mdns-airplay",
                                                       services=airplay.services(name, mac, ports[1], txt_ap,
                                                                                 txt_raop))
                    self.ap_responder.start()
                    awdl_ok = True
                except Exception as e:
                    err = f"no peer-to-peer AirPlay: {e}"
                    log.warning("AirPlay: %s", err)
                    self.awdl_release("airplay")
                    if not lan:
                        ux.stop()
                        self.uxplay = None
                        self.airplay_set(**self.airplay_off_state(error=err))
                        raise
            self.ap_exits = []
            self.airplay_set(status="ready", awdl=awdl_ok, lan=lan, error=err, idle_minutes=idle,
                             idle_until=time.time() + idle * 60 if idle else None)
            log.info("AirPlay on as %r (%s%s, port %d, idle off after %s min)", name,
                     "AWDL" if awdl_ok else "", " + LAN" if lan and awdl_ok else ("LAN" if lan else ""), ports[1],
                     idle or "no")

    def airplay_off(self, why="requested", error=None):
        with self.airplay_lock:
            was = self.state["airplay"]["mode"] == "on"
            if self.ap_responder:
                self.ap_responder.stop()
                self.ap_responder = None
            ux, self.uxplay = self.uxplay, None
            had_peers = bool(self.state["airplay"].get("peers"))
            if ux:
                ux.stop()
                if had_peers and "airplay" in self.holders:
                    time.sleep(AIRPLAY_LINGER)
            if "airplay" in self.holders and self.state["airplay"].get("sink"):
                self._awdl_airplay(False)               # AWDL may stay up for AirDrop: plain flags again
            self.awdl_release("airplay")
            self.airplay_set(**self.airplay_off_state(error=error))
        if was:
            log.info("AirPlay off (%s)", why)

    def _awdl_airplay(self, on):
        """Tell the AWDL backend we are (not) an AirPlay sink. Without it a Mac/iPhone refuses to stream over AWDL
        ("not an Apple TV"); an older kernel without SET_ROLE only logs it (LAN AirPlay still works)."""
        with self.awdl_lock:
            b = self.backend
            if b is None or not hasattr(b, "set_airplay") or self.state["awdl"] != "up":
                return
            try:
                st = b.set_airplay(on)
                self.airplay_set(sink=bool(on), dps_flags=st.get("dps_flags"))
            except Exception as e:      # keep AirPlay/AirDrop going
                log.warning("AWDL AirPlay sink %s: %s", "on" if on else "off", e)
                self.airplay_set(sink=False, dps_flags=None)

    def _airplay_event(self, ev):
        kind = ev["type"]
        if kind == "pin":
            until = time.time() + 120
            self.airplay_set(pin=ev["pin"], pin_until=until)
            self.emit({"event": "airplay_pin", "pin": ev["pin"], "until": until,
                       "client": self.state["airplay"].get("client")})
        elif kind == "request":
            client = {"name": ev["name"], "model": ev["model"], "deviceid": ev["deviceid"]}
            self.airplay_set(client=client)
            self.emit({"event": "airplay_client", "client": client})

    def _airplay_exit(self, ux, code):
        """UxPlay ended on its own: start it again (a crash in a stream should not end the mode), unless it keeps
        dying."""
        def again():
            with self.airplay_lock:
                if self.uxplay is not ux or self.state["airplay"]["mode"] != "on":
                    return
                now = time.monotonic()
                self.ap_exits = [t for t in self.ap_exits if now - t < 60] + [now]
                if len(self.ap_exits) > AIRPLAY_RESTARTS:
                    self.airplay_off("UxPlay keeps exiting", error=f"UxPlay exited ({code}): "
                                     + " | ".join(ux.tail[-2:]))
                    return
                log.warning("UxPlay exited (%s): starting it again", code)
                try:
                    ux.start()
                except Exception as e:
                    self.airplay_off("UxPlay restart failed", error=str(e))
        threading.Thread(target=again, name="uxplay-restart", daemon=True).start()

    def airplay_tick(self):
        ap = self.state["airplay"]
        if ap["mode"] != "on" or not ap.get("port"):
            return
        peers = airplay.peers(ap["port"])
        now = time.time()
        kw = {}
        if peers != ap.get("peers"):
            kw["peers"] = peers
        status = "streaming" if peers else "ready"
        if status != ap["status"] and ap["status"] in ("ready", "streaming"):
            kw["status"] = status
        if not peers and ap.get("client") and ap["status"] == "streaming":
            kw["client"] = None
        idle = ap.get("idle_minutes") or 0
        if peers and idle:
            kw["idle_until"] = now + idle * 60
        if ap.get("pin_until") and now > ap["pin_until"]:
            kw.update(pin=None, pin_until=None)
        if kw:
            self.airplay_set(**kw)
        if not peers and idle and ap.get("idle_until") and now >= ap["idle_until"]:
            self.airplay_off(f"no sender for {idle} min")

    # ------------------------------------------------------------------------------------------------ power
    def suspend(self, why):
        log.info("stopping everything: %s", why)
        self.stop_ops.set()
        self.receive_off(why, graceful=False)
        self.airplay_off(why)
        rx = self.draining
        if rx:
            rx.drain(0)                                 # an upload let to finish after the window: cut it now
        self.awdl_release("*", force=True)
        ble.stop()
        with self.lock:
            self.ble_users = 0
        self.stop_ops.clear()

    def monitor(self):
        lid_t = 0.0
        while True:
            time.sleep(3)
            try:
                with self.lock:
                    mode, until = self.state["mode"], self.state["receive_until"]
                if mode == "receive" and until and time.time() >= until:
                    self.receive_off("receive window over")
                self.airplay_tick()
                active = bool(self.holders)
                if not active:
                    continue
                if not wlan_up(self.cfg["wlan"]):
                    self.suspend(f"{self.cfg['wlan']} is down")
                    self.set(error=f"stopped: {self.cfg['wlan']} went down")
                    continue
                if time.monotonic() - lid_t > 5:
                    lid_t = time.monotonic()
                    if lid_closed():
                        self.suspend("lid closed")
                        continue
                if self.backend and not self.backend.running() and self.state["awdl"] == "up":
                    log.warning("AWDL stopped underneath us (firmware restart?)")
                    self.suspend("AWDL stopped")
                    self.set(error="AWDL stopped unexpectedly (Wi-Fi restart?)")
                    continue
                if self.backend:
                    self.backend.tick()
                    if self.neigh:
                        self.neigh.update(self.backend.peers())
                    rf = self.backend.status().get("rings_free")
                    if rf != self.state.get("rings_free"):
                        self.set(rings_free=rf)
            except Exception as e:     # keep monitoring
                log.warning("monitor: %s", e)


def wlan_up(iface):
    try:
        with open(f"/sys/class/net/{iface}/operstate") as f:
            return f.read().strip() in ("up", "unknown")
    except OSError:
        return False


def lid_closed():
    try:
        r = subprocess.run(["busctl", "--system", "get-property", "org.freedesktop.login1", "/org/freedesktop/login1",
                            "org.freedesktop.login1.Manager", "LidClosed"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() == "b true"
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------------------------------------------------- control

class Control:
    def __init__(self, d):
        self.d = d
        try:
            os.unlink(config.SOCKET)
        except FileNotFoundError:
            pass
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(config.SOCKET)
        os.chmod(config.SOCKET, 0o666)      # access is checked per connection (SO_PEERCRED)
        self.s.listen(16)

    def serve(self):
        while True:
            c, _ = self.s.accept()
            threading.Thread(target=self.client, args=(c,), daemon=True).start()

    def allowed(self, uid):
        if uid == 0:
            return True
        pw = self.d.owner()
        return pw is not None and pw.pw_uid == uid

    def client(self, c):
        try:
            pid, uid, gid = struct.unpack("3i", c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            f = c.makefile("rb")

            def reply(obj):
                c.sendall((json.dumps(obj) + "\n").encode())

            if not self.allowed(uid):
                reply({"ok": False, "error": "not allowed: only root and the desktop user"})
                return
            for line in f:
                try:
                    req = json.loads(line)
                    cmd = req.get("cmd")
                except ValueError:
                    reply({"ok": False, "error": "bad JSON"})
                    continue
                try:
                    if self.handle(cmd, req, uid, reply, c):
                        return
                except Exception as e:
                    log.warning("%s: %s", cmd, e)
                    reply({"ok": False, "error": str(e)})
        except OSError:
            pass
        finally:
            with self.d.lock:
                if c in self.d.subs:
                    self.d.subs.remove(c)
            c.close()

    def handle(self, cmd, req, uid, reply, c):
        d = self.d
        if cmd == "status":
            reply({"ok": True, "state": d.state})
        elif cmd == "receive":
            if req.get("on", True):
                d.receive_on(req.get("minutes") or d.cfg["receive_minutes"], req.get("from") or "everyone")
            else:
                d.receive_off()
            reply({"ok": True, "state": d.state})
        elif cmd == "contacts":
            reply({"ok": True, "contacts": d.contacts_info()})
        elif cmd == "airplay":
            if req.get("on", True):
                d.airplay_on(req.get("minutes"))
            else:
                d.airplay_off()
            reply({"ok": True, "state": d.state})
        elif cmd == "devices":
            devs = d.devices(float(req.get("secs") or 12), emit=reply if req.get("stream") else None)
            reply({"ok": True, "devices": devs})
        elif cmd == "send":
            files = req.get("files") or []
            if not files or not all(isinstance(x, str) and os.path.isabs(x) for x in files):
                reply({"ok": False, "error": "files: absolute paths"})
                return False
            t = d.send(files, uid, req.get("to"), float(req.get("secs") or 20), progress=reply)
            reply({"ok": t["state"] == "done", "transfer": t, **({"error": t["error"]} if t["error"] else {})})
        elif cmd == "cancel":
            ok, err = d.cancel(req.get("id"))
            reply({"ok": ok, **({"error": err} if err else {})})
        elif cmd == "answer":
            ok, err = d.answer(req.get("id"), bool(req.get("accept")))
            reply({"ok": ok, **({"error": err} if err else {})})
        elif cmd == "subscribe":
            reply({"ok": True})
            with d.lock:
                d.subs.append(c)
            c.recv(1)       # until the client closes
            return True
        elif cmd == "suspend":
            if uid != 0:
                reply({"ok": False, "error": "root only"})
            else:
                d.suspend(req.get("why") or "system suspend")
                reply({"ok": True})
        else:
            reply({"ok": False, "error": f"unknown cmd {cmd!r}"})
        return False


def main():
    cfg = config.load()
    logging.basicConfig(level=getattr(logging, cfg["log_level"].upper(), logging.INFO),
                        format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    os.makedirs(config.RUN_DIR, mode=0o755, exist_ok=True)
    d = Daemon(cfg)
    ctl = Control(d)

    def bye(*_):
        d.suspend("daemon stopping")
        for f in (config.SOCKET, config.STATE_FILE):
            try:
                os.unlink(f)
            except OSError:
                pass
        os._exit(0)

    import faulthandler
    faulthandler.register(signal.SIGUSR1)       # `kill -USR1` dumps every thread's stack to the journal
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    threading.Thread(target=d.monitor, daemon=True, name="monitor").start()
    log.info("omarchy-airdropd ready (%s, instance %s)", cfg["name"], d.instance)
    ctl.serve()


if __name__ == "__main__":
    main()
