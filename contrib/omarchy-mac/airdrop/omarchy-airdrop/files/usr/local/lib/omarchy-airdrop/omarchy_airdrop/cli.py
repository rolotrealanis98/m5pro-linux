# SPDX-License-Identifier: MIT
"""omarchy-airdrop: the user command for the AirDrop service.

  omarchy-airdrop status [--json]
  omarchy-airdrop receive on [--minutes N] [--contacts] | off [--json]
  omarchy-airdrop contacts import FILE.vcf | list | clear | status
  omarchy-airdrop devices [--secs N] [--json | --stream]
  omarchy-airdrop cancel [ID]
  omarchy-airdrop send FILE... [--to NAME|ID] [--secs N] [--json]
  omarchy-airdrop accept [ID] | decline [ID]
  omarchy-airdrop watch
  omarchy-airdrop pick-send [FILE...]     file chooser (when no FILE), device chooser, send; for the menu and Folio
  omarchy-airdrop airplay on [--minutes N] | off | toggle | status [--json]
                                          AirPlay receiver (UxPlay): iPhones and Macs mirror or play to this Mac,
                                          peer-to-peer over AWDL (no shared Wi-Fi needed) and on the LAN

Receiving: from everyone, or (--contacts) only from senders whose Apple-signed record matches a contact imported from
a vCard file. Sending reaches Apple devices set to Everyone (an iPhone for 10 minutes): being a "contact" for them needs
an Apple ID identity this Mac does not have.
Exit codes: 0 ok, 1 failed, 2 usage, 3 daemon not running.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time

from . import config, contacts


class NoDaemon(Exception):
    pass


def connect():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(config.SOCKET)
    except OSError:
        raise NoDaemon("omarchy-airdropd is not running (sudo systemctl enable --now omarchy-airdropd)") from None
    return s


def call(req, on_event=None):
    """Send one request; pass event lines to on_event; return the final {"ok": ...} reply."""
    s = connect()
    try:
        s.sendall((json.dumps(req) + "\n").encode())
        f = s.makefile("rb")
        for line in f:
            msg = json.loads(line)
            if "ok" in msg:
                return msg
            if on_event:
                on_event(msg)
        return {"ok": False, "error": "daemon closed the connection"}
    finally:
        s.close()


def size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000


def notify(summary, body="", urgency="normal"):
    try:
        subprocess.run(["notify-send", "-a", "AirDrop", "-u", urgency, "-i", "folder-download", summary, body],
                       timeout=5, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass


def print_status(st):
    mode = st["mode"]
    if mode == "receive" and st.get("receive_until"):
        left = max(0, int(st["receive_until"] - time.time()))
        who = "contacts only" if st.get("receive_from") == "contacts" else "Everyone"
        print(f"mode: receive, {who} ({left // 60}:{left % 60:02d} left)")
    else:
        print("mode: off")
    print(f"name: {st['name']}")
    print(f"awdl: {st['awdl']} ({st['backend']})" + (f", {st['rings_free']} peer rings free" if st.get("rings_free") is not None else ""))
    if st.get("busy"):
        print(f"busy: {st['busy']}")
    if st.get("airplay"):
        print_airplay(st["airplay"])
    if st.get("error"):
        print(f"error: {st['error']}")
    c = st.get("contacts") or {}
    print(f"contacts: {c.get('count') or 0} imported" + (f", {st['contacts_refused']} non-contact sender(s) ignored"
                                                          if st.get("receive_from") == "contacts" else ""))
    for a in st.get("pending_asks", []):
        print(f"ask {a['id']}: {a['sender']} wants to send {', '.join(f['name'] for f in a['files'])} ({size(a['bytes'])})")
    for t in st.get("transfers", [])[:5]:
        arrow = "from" if t["direction"] == "in" else "to"
        print(f"{time.strftime('%H:%M', time.localtime(t['started']))} {t['state']:8} {', '.join(t['files'])} {arrow} {t['peer'] or '?'}"
              + (f": {t['error']}" if t.get("error") else ""))


def print_airplay(ap):
    if ap["mode"] != "on":
        print("airplay: off" + (f" ({ap['error']})" if ap.get("error") else ""))
        return
    where = " + ".join(w for w, on in (("peer-to-peer (AWDL)", ap.get("awdl")), ("LAN", ap.get("lan"))) if on)
    print(f"airplay: {ap['status']} as “{ap['name']}” on {where or 'nothing'}, port {ap.get('port')}")
    for p in ap.get("peers") or []:
        print(f"  sender {p['addr']}" + (f"%{p['iface']}" if p.get("iface") else "") + f" ({p['via']})")
    if ap.get("client"):
        print(f"  last sender: {ap['client']['name']} ({ap['client']['model']})")
    if ap.get("pin"):
        print(f"  code to enter on the sender: {ap['pin']}")
    if ap.get("idle_until"):
        left = max(0, int(ap["idle_until"] - time.time()))
        print(f"  turns off after {left // 60}:{left % 60:02d} without a sender")
    if ap.get("error"):
        print(f"  note: {ap['error']}")


def do_send(files, to, secs, as_json, notify_user=False):
    files = [os.path.abspath(f) for f in files]
    missing = [f for f in files if not os.path.exists(f)]
    if missing:
        print(f"no such file: {missing[0]}", file=sys.stderr)
        return 2

    def ev(e):
        if as_json:
            print(json.dumps(e), flush=True)
        elif e.get("event") == "progress":
            pct = f" {100 * e['sent'] // e['total']}%" if e.get("total") else ""
            print(f"{e['phase']}{pct} {e.get('detail') or ''}".rstrip(), flush=True)

    res = call({"cmd": "send", "files": files, "to": to, "secs": secs}, ev)
    if as_json:
        print(json.dumps(res))
    elif res.get("ok"):
        print(f"sent to {res['transfer']['peer']}")
    else:
        print(f"failed: {res.get('error')}", file=sys.stderr)
    if notify_user:
        t = res.get("transfer") or {}
        names = ", ".join(t.get("files") or [os.path.basename(f) for f in files])
        if res.get("ok"):
            notify("AirDrop", f"Sent {names} to {t.get('peer')}")
        else:
            notify("AirDrop: not sent", f"{names}: {res.get('error')}", "critical")
    return 0 if res.get("ok") else 1


def pick_send(files):
    if not files:
        r = subprocess.run(["omarchy-file-select", "--title", "Send with AirDrop", "--multiple"],
                           capture_output=True, text=True)
        if r.returncode == 1:
            return 0
        if r.returncode:
            notify("AirDrop", "The file chooser did not open", "critical")
            return 1
        files = [l for l in r.stdout.splitlines() if l]
        if not files:
            return 0
    notify("AirDrop", "Looking for devices… (the other Mac or iPhone needs AirDrop set to Everyone, screen on)")
    res = call({"cmd": "devices", "secs": 12})
    devs = res.get("devices") or []
    if not res.get("ok"):
        notify("AirDrop", f"Cannot look for devices: {res.get('error')}", "critical")
        return 1
    if not devs:
        notify("AirDrop: nobody found", "No device answered. On the iPhone or Mac: AirDrop > Everyone for 10 minutes, "
               "screen on, close by.", "critical")
        return 1
    if len(devs) == 1:
        target = devs[0]
    else:
        opts = [f"{d['name']}\t{d['id']}" for d in devs]
        r = subprocess.run(["omarchy-menu-select", "AirDrop to"] + opts, capture_output=True, text=True)
        choice = r.stdout.strip()
        if r.returncode or not choice:
            return 0
        target = next((d for d in devs if choice.endswith(d["id"]) or choice == d["name"]), None)
        if not target:
            return 0
    return do_send(files, target["id"], 25, False, notify_user=True)


def do_contacts(a):
    """contacts import|list|clear (as the desktop user: the file is in their home), status (the daemon's view)."""
    if a.op != "status" and os.geteuid() == 0:
        print("run this as the desktop user (the contacts file lives in their home)", file=sys.stderr)
        return 2
    path = contacts.book_path(os.path.expanduser("~"))
    if a.op == "import":
        if not a.file:
            print("contacts import FILE.vcf", file=sys.stderr)
            return 2
        try:
            with open(a.file, encoding="utf-8", errors="replace") as f:
                cards = contacts.parse_vcards(f.read())
        except OSError as e:
            print(f"cannot read {a.file}: {e}", file=sys.stderr)
            return 1
        if not cards:
            print(f"no contact with an email address or a phone number in {a.file}", file=sys.stderr)
            return 1
        contacts.save_book(path, cards, a.file)
        ne, np = sum(len(c["emails"]) for c in cards), sum(len(c["phones"]) for c in cards)
        print(f"imported {len(cards)} contacts ({ne} email addresses, {np} phone numbers) into {path}")
    elif a.op == "list":
        d = contacts.read_book(path, os.getuid())
        for c in (d or {}).get("contacts", []):
            print(f"{c['name']}\t{', '.join(c['emails'] + c['phones'])}")
        if not d:
            print("no contacts imported (omarchy-airdrop contacts import FILE.vcf)", file=sys.stderr)
        return 0
    elif a.op == "clear":
        try:
            os.unlink(path)
            print(f"removed {path}")
        except FileNotFoundError:
            print("no contacts imported")
    try:
        r = call({"cmd": "contacts"})        # the daemon reloads the file and says what it sees
    except NoDaemon:
        return 0 if a.op != "status" else 3
    if not r.get("ok"):
        print(f"daemon: {r.get('error')}", file=sys.stderr)
        return 1
    if a.op == "status":
        print(f"{r['contacts']['count']} contacts imported (as the daemon reads {path})")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="omarchy-airdrop", description="AirDrop for Omarchy")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("receive")
    p.add_argument("onoff", choices=["on", "off"])
    p.add_argument("--minutes", type=int, default=None)
    p.add_argument("--contacts", action="store_true", help="only senders that are in the imported contacts")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("contacts")
    p.add_argument("op", choices=["import", "list", "clear", "status"])
    p.add_argument("file", nargs="?")
    p = sub.add_parser("devices")
    p.add_argument("--secs", type=float, default=12)
    p.add_argument("--json", action="store_true")
    p.add_argument("--stream", action="store_true", help="JSON lines: device events, then scan_done")
    p = sub.add_parser("cancel")
    p.add_argument("id", nargs="?")
    p = sub.add_parser("send")
    p.add_argument("files", nargs="+")
    p.add_argument("--to")
    p.add_argument("--secs", type=float, default=20)
    p.add_argument("--json", action="store_true")
    for name in ("accept", "decline"):
        p = sub.add_parser(name)
        p.add_argument("id", nargs="?")
    sub.add_parser("watch")
    p = sub.add_parser("pick-send")
    p.add_argument("files", nargs="*")
    p = sub.add_parser("airplay")
    p.add_argument("op", choices=["on", "off", "toggle", "status"])
    p.add_argument("--minutes", type=int, default=None, help="off after N minutes without a sender (0 = never)")
    p.add_argument("--json", action="store_true")
    sub.add_parser("_suspend")          # the sleep unit (root): stop AWDL before suspend
    a = ap.parse_args(argv)
    if not a.cmd:
        print(__doc__.strip())
        return 2
    try:
        if a.cmd == "status":
            r = call({"cmd": "status"})
            if a.json:
                print(json.dumps(r["state"]))
            else:
                print_status(r["state"])
            return 0
        if a.cmd == "receive":
            r = call({"cmd": "receive", "on": a.onoff == "on", "minutes": a.minutes,
                      "from": "contacts" if a.contacts else "everyone"})
            if a.json:
                print(json.dumps(r))
            elif r.get("ok"):
                print_status(r["state"])
            else:
                print(f"failed: {r.get('error')}", file=sys.stderr)
            return 0 if r.get("ok") else 1
        if a.cmd == "contacts":
            return do_contacts(a)
        if a.cmd == "devices":
            if a.stream:
                r = call({"cmd": "devices", "secs": a.secs, "stream": True},
                         lambda e: print(json.dumps(e), flush=True) if e.get("event") == "device" else None)
                print(json.dumps({"event": "scan_done", "ok": r.get("ok"), "devices": r.get("devices", []),
                                  **({"error": r["error"]} if r.get("error") else {})}), flush=True)
                return 0 if r.get("ok") else 1
            r = call({"cmd": "devices", "secs": a.secs})
            if not r.get("ok"):
                print(f"failed: {r.get('error')}", file=sys.stderr)
                return 1
            if a.json:
                print(json.dumps(r["devices"]))
            else:
                for d in r["devices"]:
                    print(f"{d['name']}\t{d['kind']}\t{d['model'] or '?'}\t{d['id']}")
                if not r["devices"]:
                    print("no devices found", file=sys.stderr)
            return 0
        if a.cmd == "send":
            return do_send(a.files, a.to, a.secs, a.json)
        if a.cmd == "cancel":
            r = call({"cmd": "cancel", "id": a.id})
            if not r.get("ok"):
                print(f"failed: {r.get('error')}", file=sys.stderr)
            return 0 if r.get("ok") else 1
        if a.cmd in ("accept", "decline"):
            r = call({"cmd": "answer", "id": a.id, "accept": a.cmd == "accept"})
            if not r.get("ok"):
                print(f"failed: {r.get('error')}", file=sys.stderr)
            return 0 if r.get("ok") else 1
        if a.cmd == "watch":
            s = connect()
            s.sendall(b'{"cmd": "subscribe"}\n')
            for line in s.makefile("rb"):
                sys.stdout.write(line.decode())
                sys.stdout.flush()
            return 0
        if a.cmd == "airplay":
            if a.op in ("status", "toggle"):
                st = call({"cmd": "status"})["state"]
                if a.op == "status":
                    if a.json:
                        print(json.dumps(st.get("airplay")))
                    else:
                        print_airplay(st.get("airplay") or {"mode": "off"})
                    return 0
                a.op = "off" if (st.get("airplay") or {}).get("mode") == "on" else "on"
            r = call({"cmd": "airplay", "on": a.op == "on", "minutes": a.minutes})
            if a.json:
                print(json.dumps(r))
            elif r.get("ok"):
                print_airplay(r["state"]["airplay"])
            else:
                print(f"failed: {r.get('error')}", file=sys.stderr)
            return 0 if r.get("ok") else 1
        if a.cmd == "_suspend":
            r = call({"cmd": "suspend", "why": "system suspend"})
            return 0 if r.get("ok") else 1
        if a.cmd == "pick-send":
            return pick_send(a.files)
    except NoDaemon as e:
        print(e, file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
