"""Fake D-Bus services for the continuity tests: BlueZ (org.bluez), obexd (org.bluez.obex), PipeWire telephony
(org.pipewire.Telephony) and a notification server (org.freedesktop.Notifications).

Run inside `dbus-run-session`; the daemons under test get DBUS_SYSTEM_BUS_ADDRESS = the session bus address, so
"system" and "session" are the same private bus. Each fake service has its own connection, so two services can
export the same object path ("/" for ObjectManager).
"""
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

# interface -> {"props": {name: signature}, "methods": {name: (in_sig, out_sig)}, "signals": {name: sig}}
IFACES = {
    "org.bluez.Adapter1": {"props": {"Address": "s", "Powered": "b", "Discoverable": "b", "Pairable": "b",
                                     "DiscoverableTimeout": "u", "Name": "s", "Alias": "s"},
                           "methods": {}},
    "org.bluez.LEAdvertisingManager1": {"props": {"SupportedInstances": "y", "ActiveInstances": "y"},
                                        "methods": {"RegisterAdvertisement": ("oa{sv}", ""),
                                                    "UnregisterAdvertisement": ("o", "")}},
    "org.bluez.Device1": {"props": {"Address": "s", "Name": "s", "Alias": "s", "Paired": "b", "Bonded": "b",
                                    "Trusted": "b", "Connected": "b", "ServicesResolved": "b", "UUIDs": "as",
                                    "Adapter": "o"},
                          "methods": {"Connect": ("", ""), "Disconnect": ("", ""), "ConnectProfile": ("s", "")}},
    "org.bluez.Bearer.LE1": {"props": {"Connected": "b", "Paired": "b", "Bonded": "b"},
                             "methods": {"Connect": ("", ""), "Disconnect": ("", "")}},
    "org.bluez.Bearer.BREDR1": {"props": {"Connected": "b", "Paired": "b", "Bonded": "b"},
                                "methods": {"Connect": ("", ""), "Disconnect": ("", "")}},
    "org.bluez.GattService1": {"props": {"UUID": "s", "Primary": "b", "Device": "o"}, "methods": {}},
    "org.bluez.GattCharacteristic1": {"props": {"UUID": "s", "Service": "o", "Value": "ay", "Notifying": "b",
                                                "Flags": "as"},
                                      "methods": {"ReadValue": ("a{sv}", "ay"), "WriteValue": ("aya{sv}", ""),
                                                  "StartNotify": ("", ""), "StopNotify": ("", "")}},
    # obexd
    "org.bluez.obex.Client1": {"props": {}, "methods": {"CreateSession": ("sa{sv}", "o"),
                                                         "RemoveSession": ("o", "")}},
    "org.bluez.obex.Session1": {"props": {"Source": "s", "Destination": "s", "Target": "s"}, "methods": {}},
    "org.bluez.obex.MessageAccess1": {"props": {}, "methods": {
        "SetFolder": ("s", ""), "ListFolders": ("a{sv}", "aa{sv}"),
        "ListMessages": ("sa{sv}", "a{oa{sv}}"), "UpdateInbox": ("", ""),
        "PushMessage": ("ssa{sv}", "oa{sv}")}},
    "org.bluez.obex.Message1": {"props": {"Folder": "s", "Subject": "s", "Timestamp": "s", "Sender": "s",
                                          "SenderAddress": "s", "Recipient": "s", "RecipientAddress": "s",
                                          "Type": "s", "Size": "t", "Status": "s", "Read": "b", "Sent": "b",
                                          "Protected": "b"},
                                "methods": {"Get": ("sb", "oa{sv}")}},
    "org.bluez.obex.Transfer1": {"props": {"Status": "s", "Name": "s", "Filename": "s", "Session": "o"},
                                 "methods": {}},
    # PipeWire telephony
    "org.pipewire.Telephony.AudioGateway1": {"props": {"Address": "s"},
                                             "methods": {"Dial": ("s", ""), "HangupAll": ("", ""),
                                                         "SendTones": ("s", "")}},
    "org.pipewire.Telephony.AudioGatewayTransport1": {"props": {"State": "s", "Codec": "y", "RejectSCO": "b"},
                                                      "methods": {"Activate": ("", "")}},
    "org.pipewire.Telephony.Call1": {"props": {"LineIdentification": "s", "IncomingLine": "s", "Name": "s",
                                               "Multiparty": "b", "State": "s"},
                                     "methods": {"Answer": ("", ""), "Hangup": ("", "")}},
    # notifications
    "org.freedesktop.Notifications": {"props": {}, "methods": {
        "Notify": ("susssasa{sv}i", "u"), "CloseNotification": ("u", ""), "GetCapabilities": ("", "as"),
        "GetServerInformation": ("", "ssss")},
        "signals": {"ActionInvoked": "us", "NotificationClosed": "uu"}},
}


def _xml(iface):
    spec = IFACES[iface]
    out = ['<node><interface name="%s">' % iface]
    for m, (i, o) in spec.get("methods", {}).items():
        out.append('<method name="%s">' % m)
        for n, t in enumerate(_split(i)):
            out.append('<arg direction="in" name="a%d" type="%s"/>' % (n, t))
        for n, t in enumerate(_split(o)):
            out.append('<arg direction="out" name="r%d" type="%s"/>' % (n, t))
        out.append("</method>")
    for s, sig in spec.get("signals", {}).items():
        out.append('<signal name="%s">%s</signal>' % (
            s, "".join('<arg name="a%d" type="%s"/>' % (n, t) for n, t in enumerate(_split(sig)))))
    for p, t in spec.get("props", {}).items():
        out.append('<property name="%s" type="%s" access="readwrite"/>' % (p, t))
    out.append("</interface></node>")
    return "".join(out)


def _split(sig):
    """Split a D-Bus signature into complete types."""
    out, i = [], 0
    while i < len(sig):
        j = i
        while sig[j] == "a":
            j += 1
        if sig[j] in "({":
            depth, k = 0, j
            while True:
                if sig[k] in "({":
                    depth += 1
                elif sig[k] in ")}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            j = k
        out.append(sig[i:j + 1])
        i = j + 1
    return out


OM_XML = """<node><interface name="org.freedesktop.DBus.ObjectManager">
<method name="GetManagedObjects"><arg direction="out" type="a{oa{sa{sv}}}"/></method>
<signal name="InterfacesAdded"><arg type="o"/><arg type="a{sa{sv}}"/></signal>
<signal name="InterfacesRemoved"><arg type="o"/><arg type="as"/></signal>
</interface></node>"""


class DBusFail(Exception):
    def __init__(self, name, msg=""):
        super().__init__(msg)
        self.name, self.msg = name, msg


class FakeService:
    """One well-known name with objects, recorded calls, and method handlers.

    handlers[(iface, method)] = fn(path, args tuple) -> return tuple (or None), may raise DBusFail.
    """

    def __init__(self, name, object_manager_path=None):
        addr = os.environ["DBUS_SESSION_BUS_ADDRESS"]
        self.conn = Gio.DBusConnection.new_for_address_sync(
            addr, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None, None)
        self.name = name
        self.objects = {}   # path -> {iface: {prop: python value}}
        self.regs = {}      # (path, iface) -> registration id
        self.calls = []     # (path, iface, method, args)
        self.handlers = {}
        self.om_path = object_manager_path
        self.om_paths = []
        if object_manager_path is not None:
            self.add_object_manager(object_manager_path)
        self.conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                            "RequestName", GLib.Variant("(su)", (name, 4)), None, Gio.DBusCallFlags.NONE, -1, None)

    # -- objects
    def _variant_props(self, iface, props):
        types = IFACES[iface]["props"]
        return {k: GLib.Variant(types[k], v) for k, v in props.items()}

    def add_object_manager(self, path):
        """An ObjectManager at `path`; it reports the objects below it that no deeper manager owns (PipeWire
        telephony has one at the root for gateways and one per gateway for its calls)."""
        self.om_paths.append(path)
        self.conn.register_object(path, Gio.DBusNodeInfo.new_for_xml(OM_XML).interfaces[0], self._om_call, None,
                                  None)

    def _manager_of(self, path):
        best = None
        for m in self.om_paths:
            if m != path and (m == "/" or path.startswith(m + "/")) and (best is None or len(m) > len(best)):
                best = m
        return best

    def _om_call(self, conn, sender, path, iface, method, params, inv):
        inv.return_value(GLib.Variant("(a{oa{sa{sv}}})", ({
            p: {i: self._variant_props(i, pr) for i, pr in ifs.items()}
            for p, ifs in self.objects.items() if self._manager_of(p) == path},)))

    def add(self, path, iface, props, signal=True):
        info = Gio.DBusNodeInfo.new_for_xml(_xml(iface)).interfaces[0]
        self.objects.setdefault(path, {})[iface] = dict(props)
        self.regs[(path, iface)] = self.conn.register_object(path, info, self._call, self._get, self._set)
        mgr = self._manager_of(path)
        if signal and mgr is not None:
            self.conn.emit_signal(None, mgr, "org.freedesktop.DBus.ObjectManager", "InterfacesAdded",
                                  GLib.Variant("(oa{sa{sv}})", (path, {iface: self._variant_props(iface, props)})))

    def remove(self, path, iface):
        self.conn.unregister_object(self.regs.pop((path, iface)))
        self.objects[path].pop(iface, None)
        if not self.objects[path]:
            del self.objects[path]
        mgr = self._manager_of(path)
        if mgr is not None:
            self.conn.emit_signal(None, mgr, "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved",
                                  GLib.Variant("(oas)", (path, [iface])))

    def set(self, path, iface, **props):
        self.objects[path][iface].update(props)
        self.conn.emit_signal(None, path, "org.freedesktop.DBus.Properties", "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", (iface, self._variant_props(iface, props), [])))

    def emit(self, path, iface, signal, sig, args):
        self.conn.emit_signal(None, path, iface, signal, GLib.Variant("(%s)" % sig, args))

    def _get(self, conn, sender, path, iface, prop):
        return GLib.Variant(IFACES[iface]["props"][prop], self.objects[path][iface][prop])

    def _set(self, conn, sender, path, iface, prop, value):
        self.objects[path][iface][prop] = value.unpack()
        self.calls.append((path, iface, "Set:" + prop, (value.unpack(),)))
        return True

    def _call(self, conn, sender, path, iface, method, params, inv):
        args = params.unpack()
        self.calls.append((path, iface, method, args))
        h = self.handlers.get((iface, method))
        out_sig = IFACES[iface]["methods"][method][1]
        try:
            ret = h(path, args) if h else None
        except DBusFail as e:
            inv.return_dbus_error(e.name, e.msg)
            return
        if out_sig:
            inv.return_value(GLib.Variant("(%s)" % out_sig, ret))
        else:
            inv.return_value(None)

    def calls_of(self, method, iface=None):
        return [c for c in self.calls if c[2] == method and (iface is None or c[1] == iface)]


class FakeNotifications(FakeService):
    def __init__(self):
        super().__init__("org.freedesktop.Notifications")
        self.shown = {}     # id -> dict
        self.closed = []
        self.next_id = 1
        self.add("/org/freedesktop/Notifications", "org.freedesktop.Notifications", {}, signal=False)
        self.handlers[("org.freedesktop.Notifications", "Notify")] = self._notify
        self.handlers[("org.freedesktop.Notifications", "CloseNotification")] = self._close
        self.handlers[("org.freedesktop.Notifications", "GetCapabilities")] = lambda p, a: (["actions", "body"],)
        self.handlers[("org.freedesktop.Notifications", "GetServerInformation")] = \
            lambda p, a: ("fake", "test", "1", "1.2")

    def _notify(self, path, a):
        app, replaces, icon, summary, body, actions, hints, timeout = a
        nid = replaces or self.next_id
        if not replaces:
            self.next_id += 1
        self.shown[nid] = {"app": app, "icon": icon, "summary": summary, "body": body,
                           "actions": dict(zip(actions[::2], actions[1::2])), "hints": hints, "timeout": timeout}
        return (nid,)

    def _close(self, path, a):
        self.closed.append(a[0])
        self.shown.pop(a[0], None)

    def invoke(self, nid, key):
        self.emit("/org/freedesktop/Notifications", "org.freedesktop.Notifications", "ActionInvoked", "us",
                  (nid, key))

    def dismiss(self, nid, reason=2):
        self.shown.pop(nid, None)
        self.emit("/org/freedesktop/Notifications", "org.freedesktop.Notifications", "NotificationClosed", "uu",
                  (nid, reason))

    def find(self, text):
        return [(i, n) for i, n in self.shown.items() if text in n["summary"] or text in n["body"]]


def spin(cond, timeout=5.0):
    """Run the main context until cond() is true. Returns cond()'s last value."""
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        v = cond()
        if v:
            return v
        ctx.iteration(False)
        time.sleep(0.01)
    return cond()


def start_daemon(argv, extra_env=None, home=None):
    env = dict(os.environ)
    env["DBUS_SYSTEM_BUS_ADDRESS"] = env["DBUS_SESSION_BUS_ADDRESS"]
    env["PYTHONUNBUFFERED"] = "1"
    if home:
        env["HOME"] = home
        env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
        env["XDG_RUNTIME_DIR"] = os.path.join(home, "run")
        os.makedirs(env["XDG_RUNTIME_DIR"], exist_ok=True)
    env.update(extra_env or {})
    return subprocess.Popen([sys.executable, "-I"] + argv, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)


def stop_daemon(p):
    p.terminate()
    try:
        out, _ = p.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
    return out


class Checker:
    def __init__(self, name):
        self.name, self.failed, self.n = name, 0, 0

    def ok(self, cond, what):
        self.n += 1
        if cond:
            print("ok   %s" % what)
        else:
            self.failed += 1
            print("FAIL %s" % what)
        return cond

    def done(self, log=""):
        if self.failed and log:
            print("---- daemon output ----\n" + log)
        print("%s: %d/%d passed" % (self.name, self.n - self.failed, self.n))
        return 1 if self.failed else 0


class FakeBluez(FakeService):
    """org.bluez with hci0 and helpers to add the iPhone and its GATT services. Never real hardware."""
    ADAPTER = "/org/bluez/hci0"

    def __init__(self):
        super().__init__("org.bluez", object_manager_path="/")
        self.add(self.ADAPTER, "org.bluez.Adapter1", {"Address": "00:00:00:00:AD:01", "Powered": True,
                                                      "Discoverable": False, "Pairable": True,
                                                      "DiscoverableTimeout": 180, "Name": "m5pro",
                                                      "Alias": "m5pro"})
        self.add(self.ADAPTER, "org.bluez.LEAdvertisingManager1", {"SupportedInstances": 8, "ActiveInstances": 0})
        self.adverts = []
        self.handlers[("org.bluez.LEAdvertisingManager1", "RegisterAdvertisement")] = \
            lambda p, a: self.adverts.append(a[0])
        self.write_handlers = {}  # char path -> fn(bytes, options)
        self.handlers[("org.bluez.GattCharacteristic1", "WriteValue")] = self._write
        self.handlers[("org.bluez.GattCharacteristic1", "StartNotify")] = \
            lambda p, a: self.set(p, "org.bluez.GattCharacteristic1", Notifying=True)

    def add_device(self, addr, name, paired=True, connected=False, resolved=False, le=True, signal=True):
        path = "%s/dev_%s" % (self.ADAPTER, addr.replace(":", "_"))
        self.add(path, "org.bluez.Device1", {"Address": addr, "Name": name, "Alias": name, "Paired": paired,
                                             "Bonded": paired, "Trusted": paired, "Connected": connected,
                                             "ServicesResolved": resolved, "UUIDs": [],
                                             "Adapter": self.ADAPTER}, signal=signal)
        self.add(path, "org.bluez.Bearer.BREDR1", {"Connected": False, "Paired": paired, "Bonded": paired},
                 signal=signal)
        if le:
            self.add(path, "org.bluez.Bearer.LE1", {"Connected": connected, "Paired": paired, "Bonded": paired},
                     signal=signal)
        return path

    def add_gatt(self, dev, n, service_uuid, chars, signal=True):
        """chars: [(uuid, flags)] -> {uuid: path}"""
        spath = "%s/service%04x" % (dev, n)
        self.add(spath, "org.bluez.GattService1", {"UUID": service_uuid, "Primary": True, "Device": dev},
                 signal=signal)
        out = {}
        for i, (uuid, flags) in enumerate(chars):
            cpath = "%s/char%04x" % (spath, n + 1 + i)
            self.add(cpath, "org.bluez.GattCharacteristic1", {"UUID": uuid, "Service": spath, "Value": b"",
                                                              "Notifying": False, "Flags": flags}, signal=signal)
            out[uuid] = cpath
        return out

    def _write(self, path, args):
        data, opts = bytes(args[0]), args[1]
        h = self.write_handlers.get(path)
        if h:
            return h(data, opts)

    def notify_value(self, cpath, data):
        self.set(cpath, "org.bluez.GattCharacteristic1", Value=bytes(data))
