#!/usr/bin/env python3
"""omarchy-iphone-messages against a fake obexd MAP client (org.bluez.obex as doc/org.bluez.obex.*.rst describes
it: Client1.CreateSession, MessageAccess1, Message1 objects that appear on MNS events, Transfer1 for Get and
PushMessage), a fake BlueZ with the iPhone connected, and a fake notification server.
    dbus-run-session -- python3 -I tests/test_dbus.py
"""
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "bt-testlib"))
from fakebus import (Checker, FakeBluez, FakeNotifications, FakeService, GLib, spin,  # noqa: E402
                     start_daemon, stop_daemon)

TOOL = os.path.join(HERE, "..", "files", "usr", "local", "bin", "omarchy-iphone-messages")
SESSION = "/org/bluez/obex/client/session0"
M1 = "org.bluez.obex.Message1"


def bmsg(name, tel, body):
    msg = "BEGIN:MSG\r\n%s\r\nEND:MSG\r\n" % body
    return ("BEGIN:BMSG\r\nVERSION:1.0\r\nSTATUS:UNREAD\r\nTYPE:SMS_GSM\r\nFOLDER:telecom/msg/INBOX\r\n"
            "BEGIN:VCARD\r\nVERSION:2.1\r\nN:%s\r\nTEL:%s\r\nEND:VCARD\r\nBEGIN:BENV\r\nBEGIN:BBODY\r\n"
            "CHARSET:UTF-8\r\nLENGTH:%d\r\n%sEND:BBODY\r\nEND:BENV\r\nEND:BMSG\r\n"
            % (name, tel, len(msg.encode()), msg)).encode()


class FakeObex(FakeService):
    def __init__(self):
        super().__init__("org.bluez.obex", object_manager_path="/")
        self.add("/org/bluez/obex", "org.bluez.obex.Client1", {}, signal=False)
        self.inbox = {}     # handle -> (props, bmsg bytes)
        self.listed = set()  # handles the daemon may list (MNS-only messages are not in the listing yet)
        self.pushed = []
        self.ntransfer = 0
        self.handlers[("org.bluez.obex.Client1", "CreateSession")] = self.create
        self.handlers[("org.bluez.obex.Client1", "RemoveSession")] = self.remove_session
        self.handlers[("org.bluez.obex.MessageAccess1", "SetFolder")] = lambda p, a: None
        self.handlers[("org.bluez.obex.MessageAccess1", "ListMessages")] = self.list_messages
        self.handlers[("org.bluez.obex.MessageAccess1", "PushMessage")] = self.push
        self.handlers[(M1, "Get")] = self.get

    def create(self, path, a):
        self.add(SESSION, "org.bluez.obex.Session1", {"Source": "", "Destination": a[0], "Target": "map"})
        self.add(SESSION, "org.bluez.obex.MessageAccess1", {})
        return (SESSION,)

    def remove_session(self, path, a):
        for (p, i) in list(self.regs):
            if p.startswith(SESSION):
                self.remove(p, i)

    def msg_path(self, h):
        return "%s/message%s" % (SESSION, h)

    def ensure(self, h, signal=True):
        p = self.msg_path(h)
        if (p, M1) not in self.regs:
            self.add(p, M1, self.inbox[h][0], signal=signal)
        return p

    def list_messages(self, path, a):
        out = {}
        for h in sorted(self.listed):
            p = self.ensure(h, signal=False)
            out[p] = self._variant_props(M1, self.objects[p][M1])
        return (out,)

    def new_message(self, h, props, data, via_mns=True):
        self.inbox[h] = (props, data)
        if via_mns:
            self.ensure(h)            # MNS NewMessage: obexd adds the Message1 object
        self.listed.add(h)

    def _transfer(self, status_after):
        self.ntransfer += 1
        t = "%s/transfer%d" % (SESSION, self.ntransfer)
        self.add(t, "org.bluez.obex.Transfer1", {"Status": "queued", "Name": "", "Filename": "",
                                                 "Session": SESSION})
        GLib.timeout_add(50, lambda: (self.set(t, "org.bluez.obex.Transfer1", Status=status_after), False)[1])
        return t

    def get(self, path, a):
        target, _att = a
        h = path.rsplit("message", 1)[1]
        with open(target, "wb") as f:
            f.write(self.inbox[h][1])
        return (self._transfer("complete"), {})

    def push(self, path, a):
        src, folder, args = a
        self.pushed.append((folder, open(src, "rb").read(), args))
        return (self._transfer("complete"), {})


def props(sender, addr, subject, ts, read=False):
    return {"Folder": "/telecom/msg/inbox", "Subject": subject, "Timestamp": ts, "Sender": sender,
            "SenderAddress": addr, "Recipient": "", "RecipientAddress": "", "Type": "sms-gsm", "Size": 40,
            "Status": "complete", "Read": read, "Sent": False, "Protected": False}


def main():
    t = Checker("messages/dbus")
    bz = FakeBluez()
    bz.add_device("AA:BB:CC:00:00:02", "Rolando’s iPhone", connected=True, resolved=True)
    ob = FakeObex()
    notes = FakeNotifications()
    ob.new_message("0001", props("Old", "+1", "old one", "20261206T100000", read=True), bmsg("Old", "+1", "old"),
                   via_mns=False)
    ob.new_message("0002", props("Older", "+2", "unread but old", "20261206T090000"), bmsg("Older", "+2", "x"),
                   via_mns=False)
    home = tempfile.mkdtemp(dir=os.environ.get("TEST_TMP"))
    bindir = os.path.join(home, "bin")
    os.makedirs(bindir)
    with open(os.path.join(bindir, "fuzzel"), "w") as f:
        f.write("#!/bin/sh\necho 'Voy en camino'\n")
    os.chmod(os.path.join(bindir, "fuzzel"), 0o755)
    env = {"PATH": bindir + ":" + os.environ["PATH"], "MAP_POLL_SECONDS": "2"}
    p = start_daemon([TOOL, "daemon"], home=home, extra_env=env)

    def cli(*a):
        q = start_daemon([TOOL] + list(a), home=home, extra_env=env)
        spin(lambda: q.poll() is not None, 20)
        return q.returncode, q.stdout.read()
    try:
        t.ok(spin(lambda: ob.calls_of("CreateSession")), "MAP session created with the iPhone")
        cs = ob.calls_of("CreateSession")[0][3] if ob.calls_of("CreateSession") else ("", {})
        t.ok(cs[0] == "AA:BB:CC:00:00:02" and cs[1].get("Target") == "map", "CreateSession(address, Target=map)")
        t.ok(spin(lambda: ob.calls_of("ListMessages")), "inbox listed")
        spin(lambda: False, 0.5)
        t.ok(not notes.shown, "messages already on the iPhone are not announced")
        ob.new_message("0003", props("Ana", "+5215512345678", "¿Llegas a las 8?", "20261207T101500"),
                       bmsg("Ana", "+5215512345678", "¿Llegas a las 8?\nTe espero <3"))
        got = spin(lambda: notes.find("Ana"))
        t.ok(bool(got), "new message (MNS) -> notification")
        nid, n = got[0] if got else (0, {})
        t.ok(n.get("summary") == "Ana (+5215512345678)", "sender and number: %r" % n.get("summary"))
        t.ok(n.get("body") == "¿Llegas a las 8?\nTe espero &lt;3", "full text from GetMessage: %r" % n.get("body"))
        t.ok(n.get("actions") == {"reply": "Reply", "read": "Mark read"}, "Reply / Mark read")
        rt = os.path.join(home, "run", "omarchy-iphone")
        t.ok(not [f for f in os.listdir(rt) if f.startswith("msg-")], "fetched message file removed")
        notes.invoke(nid, "read")
        t.ok(spin(lambda: any(c[2] == "Set:Read" and c[0].endswith("message0003") for c in ob.calls)),
             "Mark read -> Message1.Read = true")
        notes.invoke(nid, "reply")
        t.ok(spin(lambda: ob.pushed), "Reply -> PushMessage")
        if ob.pushed:
            folder, data, args = ob.pushed[0]
            t.ok(folder == "outbox", "pushed to outbox")
            t.ok(b"TEL:+5215512345678\r\n" in data and "Voy en camino".encode() in data, "bMessage to the sender")
            t.ok(args.get("Charset") == "utf8", "UTF-8 charset")
        t.ok(spin(lambda: notes.find("Sent to Ana")), "sent confirmation")
        rc, out = cli("list", "-n", "5")
        t.ok(rc == 0 and "Ana" in out and "Old" in out, "list through the daemon:\n%s" % out.strip())
        rc, out = cli("send", "+5215500000000", "hola", "desde", "Omarchy")
        t.ok(rc == 0 and len(ob.pushed) == 2 and b"hola desde Omarchy" in ob.pushed[1][1], "CLI send")
        # an iPhone that sends no MNS event: polling finds the message
        ob.new_message("0004", props("Beto", "+5215511111111", "polled", "20261207T102000"),
                       bmsg("Beto", "+5215511111111", "polled text"), via_mns=False)
        t.ok(spin(lambda: notes.find("Beto"), 8), "polling fallback finds a message without MNS")
        t.ok(len([1 for _i, x in notes.shown.items() if x["summary"].startswith("Ana (")]) == 1, "no duplicate notification")
        bz.set("/org/bluez/hci0/dev_AA_BB_CC_00_00_02", "org.bluez.Device1", Connected=False)
        t.ok(spin(lambda: ob.calls_of("RemoveSession")), "iPhone disconnected -> MAP session removed")
    finally:
        out = stop_daemon(p)
    t.ok("Traceback" not in out, "daemon printed no traceback")
    return t.done(out)


if __name__ == "__main__":
    sys.exit(main())
