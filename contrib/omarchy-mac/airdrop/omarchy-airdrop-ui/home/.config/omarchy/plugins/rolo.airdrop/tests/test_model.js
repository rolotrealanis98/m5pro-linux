const assert = require("assert")
const M = require("../AirdropModel.js")

// ---- cleanText: control and bidi characters never reach the screen
assert.strictEqual(M.cleanText("Rolando‮s iPhone\u0007\n"), "Rolando s iPhone")
assert.strictEqual(M.cleanText("  a   b  "), "a b")
assert.strictEqual(M.cleanText(null), "")
assert.strictEqual(M.cleanText("x".repeat(200), 10), "xxxxxxxxx…")

// ---- parseState
assert.strictEqual(M.parseState(""), null)
assert.strictEqual(M.parseState("[]"), null)
assert.strictEqual(M.parseState("{oops"), null)
let off = M.parseState(JSON.stringify({ version: 1, mode: "off", receive_until: null, awdl: "down", backend: "probe", busy: null, name: "m5pro Linux", error: null, pending_asks: [], transfers: [] }))
assert.deepStrictEqual([off.mode, off.receiveUntil, off.awdl, off.busy, off.name, off.error], ["off", 0, "down", "", "m5pro Linux", ""])
let rx = M.parseState(JSON.stringify({
  mode: "receive", receive_until: 1765040600.4, awdl: "up", busy: "receiving", name: "m5pro Linux",
  pending_asks: [{ id: "A1", sender: "iPhone‮", sender_model: "iPhone17,1", files: [{ name: "IMG_1.HEIC", type: "public.heic", size: 123 }], bytes: 123, expires: 1765040060 }, { nope: 1 }],
  transfers: [
    { id: "T1", direction: "in", peer: "iPhone", files: ["a.txt"], bytes: 5, state: "done", saved: ["/home/rolo/Downloads/a.txt", "relative/x", "/x\u0000y"], started: 1, finished: 2 },
    { id: "T2", direction: "weird", peer: "Mac", files: [], state: "exploded", error: "boom" },
    { id: 7 }
  ]
}))
assert.strictEqual(rx.mode, "receive")
assert.strictEqual(rx.receiveUntil, 1765040600.4)
assert.strictEqual(rx.asks.length, 1)
assert.strictEqual(rx.asks[0].sender, "iPhone")
assert.strictEqual(rx.asks[0].files[0].name, "IMG_1.HEIC")
assert.strictEqual(rx.transfers.length, 2)
assert.deepStrictEqual(rx.transfers[0].saved, ["/home/rolo/Downloads/a.txt"])
assert.strictEqual(rx.transfers[1].direction, "out")
assert.strictEqual(rx.transfers[1].state, "failed")
assert.strictEqual(M.parseState(JSON.stringify({ mode: "bogus", awdl: "bogus", busy: "x" })).mode, "off")
// caps
let many = M.parseState(JSON.stringify({ transfers: Array.from({ length: 30 }, (_, i) => ({ id: "T" + i, state: "done" })), pending_asks: Array.from({ length: 30 }, (_, i) => ({ id: "A" + i })) }))
assert.strictEqual(many.transfers.length, 10)
assert.strictEqual(many.asks.length, 5)

// ---- countdown
assert.strictEqual(M.secondsLeft(rx, 1765040590), 11)
assert.strictEqual(M.secondsLeft(rx, 1765040700), 0)
assert.strictEqual(M.secondsLeft(off, 1), 0)
assert.strictEqual(M.secondsLeft(null, 1), 0)
assert.strictEqual(M.formatCountdown(600), "10:00")
assert.strictEqual(M.formatCountdown(581), "9:41")
assert.strictEqual(M.formatCountdown(59.2), "0:59")
assert.strictEqual(M.formatCountdown(-4), "0:00")
assert.strictEqual(M.formatCountdown("x"), "0:00")

// ---- barView
const view = (extra) => M.barView(Object.assign({ hasState: true, state: off, desired: -1, seconds: 0, sending: false, scanning: false, sentFraction: -1 }, extra))
assert.deepStrictEqual(M.barView({ hasState: false }), { view: "unavailable", label: "", attention: "", airplay: "" })
assert.strictEqual(view({}).view, "off")
assert.strictEqual(view({}).label, "")
let r = view({ state: Object.assign({}, rx, { busy: "", asks: [] }), seconds: 581 })
assert.deepStrictEqual([r.view, r.label, r.attention, r.receiving], ["receiving", "9:41", "", true])
// the switch was just flipped: follow it before the daemon answers
assert.strictEqual(view({ desired: 1, seconds: 0 }).view, "receiving")
assert.strictEqual(view({ state: Object.assign({}, rx, { busy: "", asks: [] }), seconds: 300, desired: 0 }).view, "off")
// receive mode that has already run out reads as off
assert.strictEqual(view({ state: Object.assign({}, rx, { busy: "", asks: [] }), seconds: 0 }).view, "off")
// transfers
r = view({ state: Object.assign({}, rx, { busy: "receiving", asks: [] }), seconds: 100, sentFraction: 0.424 })
assert.deepStrictEqual([r.view, r.label], ["incoming", "42%"])
r = view({ sending: true, sentFraction: -1 })
assert.deepStrictEqual([r.view, r.label], ["sending", ""])
assert.strictEqual(view({ scanning: true }).view, "scanning")
// attention
assert.strictEqual(view({ state: rx, seconds: 100 }).attention, "ask")
assert.strictEqual(view({ state: Object.assign({}, off, { error: "AWDL failed" }) }).attention, "error")
assert.strictEqual(view({ state: Object.assign({}, off, { awdl: "error" }) }).attention, "error")

// ---- AirPlay receiver: the `airplay` object of state.json
assert.strictEqual(off.airplay, null)                                  // an older service: no row
assert.strictEqual(M.parseState(JSON.stringify({ airplay: "yes" })).airplay, null)
assert.strictEqual(M.parseState(JSON.stringify({ airplay: [] })).airplay, null)
const apOff = M.parseState(JSON.stringify({ airplay: { mode: "off", status: "off", name: "m5pro Linux", awdl: false, lan: true, port: null, pin: null, pin_until: null, client: null, peers: [], since: null, idle_minutes: null, idle_until: null, error: null } })).airplay
assert.deepStrictEqual([apOff.mode, apOff.status, apOff.name, apOff.lan, apOff.port, apOff.pin, apOff.client, apOff.peers.length, apOff.error], ["off", "off", "m5pro Linux", false, 0, "", null, 0, ""])
const apState = (extra) => Object.assign({ mode: "on", status: "ready", name: "m5pro Linux", awdl: true, lan: true, port: 7000, pin: null, pin_until: null, client: null, peers: [], since: 1765040000, idle_minutes: 30, idle_until: 1765041800, error: null }, extra)
const apParse = (extra) => M.parseState(JSON.stringify({ airplay: apState(extra) })).airplay
let ap = apParse({})
assert.deepStrictEqual([ap.mode, ap.status, ap.awdl, ap.lan, ap.port, ap.idleMinutes, ap.idleUntil, ap.since], ["on", "ready", true, true, 7000, 30, 1765041800, 1765040000])
// what a sender tells us is cleaned like a device name: control and bidi characters, length
ap = apParse({ client: { name: "Rolando‮'s\u0007 iPhone\n", model: "iPhone17,1", deviceid: "AA:BB:CC:DD:EE:FF" }, name: "x".repeat(200) })
assert.deepStrictEqual([ap.client.name, ap.client.model, ap.client.deviceId], ["Rolando 's iPhone", "iPhone17,1", "AA:BB:CC:DD:EE:FF"])
assert.strictEqual(ap.name.length, 80)
assert.strictEqual(apParse({ client: { name: "", model: "", deviceid: "" } }).client, null)
assert.strictEqual(apParse({ client: "iPhone" }).client, null)
// the code: digits only (and a JSON number gets its leading zero back)
assert.strictEqual(apParse({ pin: "0427", pin_until: 1765040060 }).pin, "0427")
assert.strictEqual(apParse({ pin: 427 }).pin, "0427")
assert.strictEqual(apParse({ pin: "04 27" }).pin, "")
assert.strictEqual(apParse({ pin: "<b>1</b>" }).pin, "")
assert.strictEqual(apParse({ pin: "123456789" }).pin, "")
assert.strictEqual(M.cleanPin("  9876 "), "9876")
assert.strictEqual(M.cleanPin(null), "")
assert.strictEqual(M.cleanPin(-3), "")
// off means no leftovers, whatever the service left in
ap = M.normalizeAirplay({ mode: "off", status: "streaming", awdl: true, pin: "1234", client: { name: "x" }, idle_minutes: 30, error: "UxPlay exited\u0007 (1)" })
assert.deepStrictEqual([ap.status, ap.awdl, ap.pin, ap.client, ap.idleMinutes, ap.error], ["off", false, "", null, 0, "UxPlay exited (1)"])
assert.strictEqual(apParse({ status: "weird" }).status, "starting")
assert.strictEqual(apParse({ status: "off" }).status, "starting")      // on but "off" cannot be: it is still starting
assert.strictEqual(apParse({ port: 99999 }).port, 0)
// peers: capped, via is awdl or lan
ap = apParse({ status: "streaming", peers: [{ addr: "fe80::1", iface: "awdl0", via: "awdl" }, { addr: "192.168.1.4", iface: null, via: "wifi" }, null].concat(Array.from({ length: 20 }, () => ({ addr: "x" }))) })
assert.deepStrictEqual([ap.peers[0].via, ap.peers[1].via, ap.peers[1].iface, ap.peers.length], ["awdl", "lan", "", 8])

// ---- airplayView: what the row says
const air = (extra, input) => M.airplayView(Object.assign({ airplay: apParse(extra || {}), desired: -1, nowSec: 1765040010, error: "" }, input))
assert.deepStrictEqual(M.airplayView({ airplay: null }), { supported: false, on: false, view: "unsupported", where: "none", name: "", client: "", pin: "", pinLeft: 0, error: "" })
assert.strictEqual(M.airplayView().supported, false)
let v = M.airplayView({ airplay: apOff, desired: -1, nowSec: 1 })
assert.deepStrictEqual([v.supported, v.on, v.view, v.where, v.pin, v.client], [true, false, "off", "none", "", ""])
v = air()
assert.deepStrictEqual([v.on, v.view, v.where, v.name], [true, "ready", "both", "m5pro Linux"])
assert.strictEqual(air({ lan: false }).where, "awdl")
assert.strictEqual(air({ awdl: false }).where, "lan")
assert.strictEqual(air({ awdl: false, lan: false }).where, "none")
assert.strictEqual(air({ status: "starting" }).view, "starting")
// mirroring: the client's name, if known
v = air({ status: "streaming", client: { name: "Rolando's iPhone", model: "iPhone17,1" } })
assert.deepStrictEqual([v.view, v.client], ["streaming", "Rolando's iPhone"])
assert.strictEqual(air({ status: "streaming" }).client, "")
assert.strictEqual(air({ status: "streaming", client: { name: "", model: "iPhone17,1" } }).client, "")
// the code, while it is good
v = air({ pin: "0427", pin_until: 1765040060 })
assert.deepStrictEqual([v.pin, v.pinLeft], ["0427", 50])
assert.strictEqual(air({ pin: "0427", pin_until: 1765040060 }, { nowSec: 1765040060 }).pin, "")   // run out
assert.strictEqual(air({ pin: "0427", pin_until: 1765040060 }, { nowSec: 1765040060 }).pinLeft, 0)
v = air({ pin: "0427", pin_until: null })
assert.deepStrictEqual([v.pin, v.pinLeft], ["0427", 0])             // no end given: shown until the service clears it
assert.strictEqual(air({ pin: "0427" }, { desired: 0 }).pin, "")
// the switch follows the click before the service answers
v = M.airplayView({ airplay: apOff, desired: 1, nowSec: 1 })
assert.deepStrictEqual([v.on, v.view], [true, "starting"])
v = air({}, { desired: 0 })
assert.deepStrictEqual([v.on, v.view, v.where], [false, "off", "none"])
// errors: the failed command first, else the service's
assert.strictEqual(air({ error: "no peer-to-peer AirPlay: awdl0 is down" }).error, "no peer-to-peer AirPlay: awdl0 is down")
assert.strictEqual(M.airplayView({ airplay: apOff, desired: -1, nowSec: 1, error: "failed: UxPlay is not installed\u0007" }).error, "failed: UxPlay is not installed")
assert.strictEqual(air({ error: "from the service" }, { error: "failed: from the command" }).error, "failed: from the command")

// ---- the bar's small AirPlay mark
const barAir = (a, extra) => view(Object.assign({ airplay: M.airplayView({ airplay: a, desired: -1, nowSec: 1 }) }, extra))
assert.strictEqual(view({}).airplay, "")
assert.strictEqual(barAir(apOff).airplay, "")
assert.strictEqual(barAir(apParse({})).airplay, "on")
assert.strictEqual(barAir(apParse({ status: "starting" })).airplay, "on")
assert.strictEqual(barAir(apParse({ status: "streaming" })).airplay, "streaming")
assert.strictEqual(barAir(null).airplay, "")
// AirDrop's own look is not changed by it
r = barAir(apParse({ status: "streaming" }), { sending: true })
assert.deepStrictEqual([r.view, r.airplay], ["sending", "streaming"])
r = barAir(apParse({}), { state: Object.assign({}, rx, { busy: "", asks: [] }), seconds: 581 })
assert.deepStrictEqual([r.view, r.label, r.attention, r.airplay], ["receiving", "9:41", "", "on"])
assert.strictEqual(M.barView({ hasState: false, airplay: M.airplayView({ airplay: apParse({}), desired: -1, nowSec: 1 }) }).airplay, "")
// the service's own error still marks the icon; AirPlay's does not
assert.strictEqual(barAir(apParse({ error: "no peer-to-peer AirPlay" })).attention, "")
assert.deepStrictEqual(M.showAirplayArguments(), ["hyprctl", "dispatch", 'hl.dsp.focus({ workspace = "name:AirPlay" })'])

// ---- bytes
const fmt = (v, d) => v.toFixed(d)
assert.strictEqual(M.formatBytes(0, fmt), "0 B")
assert.strictEqual(M.formatBytes(999, fmt), "999 B")
assert.strictEqual(M.formatBytes(2100000, fmt), "2.1 MB")
assert.strictEqual(M.formatBytes(45300000, fmt), "45 MB")
assert.strictEqual(M.formatBytes(-1, fmt), "")
assert.strictEqual(M.formatBytes("x", fmt), "")

// ---- devices
const devs = M.normalizeDevices([
  { id: "b", name: "Studio", model: "Mac14,14", kind: "mac" },
  { id: "a", name: "Alice's iPhone", kind: "iphone" },
  { id: "c", name: "iPad", kind: "ipad" },
  { id: "d", name: "Thing", kind: "toaster" },
  { name: "no id" },
  null,
  { id: "e", name: "‮bad", kind: "iphone" }
])
assert.deepStrictEqual(devs.map(d => d.id), ["a", "e", "c", "b", "d"])
assert.strictEqual(devs[1].name, "bad")
assert.strictEqual(devs[4].kind, "unknown")
assert.strictEqual(M.normalizeDevice({ id: 12 }).id, "12")
assert.strictEqual(M.normalizeDevice({ id: "x" }).name, "x")
assert.strictEqual(M.deviceGlyph({ kind: "iphone" }), M.glyph("phone"))
assert.strictEqual(M.deviceGlyph({ kind: "ipad" }), M.glyph("tablet"))
assert.strictEqual(M.deviceGlyph({ kind: "mac", name: "Rolando's MacBook Pro" }), M.glyph("laptop"))
assert.strictEqual(M.deviceGlyph({ kind: "mac", name: "Rolando's Mac Studio M2" }), M.glyph("desktop"))
assert.strictEqual(M.deviceGlyph({ kind: "mac", name: "Mac", model: "Mac14,14" }), M.glyph("laptop"))
assert.strictEqual(M.deviceGlyph({ kind: "unknown" }), M.glyph("unknown"))
assert.strictEqual(M.glyph("laptop").length, 2)  // a supplementary-plane code point is a surrogate pair
assert.strictEqual(M.glyph("nope"), "")

// ---- events from `send --json`
assert.deepStrictEqual(M.parseEvent('{"event":"progress","transfer":"T1","phase":"upload","detail":"a.txt","sent":10,"total":100}'),
  { kind: "progress", phase: "upload", detail: "a.txt", sent: 10, total: 100 })
assert.strictEqual(M.parseEvent("not json"), null)
assert.strictEqual(M.parseEvent(""), null)
assert.strictEqual(M.parseEvent('{"event":"state"}'), null)
assert.strictEqual(M.parseEvent('{"event":"progress","phase":"weird"}').phase, "")
let fin = M.parseEvent('{"ok":false,"error":"no such device"}')
assert.deepStrictEqual([fin.kind, fin.ok, fin.error], ["result", false, "no such device"])
fin = M.parseEvent('{"ok":true,"transfer":{"id":"T9","direction":"out","peer":"iPhone","files":["a"],"state":"done"}}')
assert.strictEqual(fin.transfer.state, "done")

// ---- payloads and argv
assert.deepStrictEqual(M.pathsFromPayload('["/a/b.png","rel","/c d/e.txt"]'), ["/a/b.png", "/c d/e.txt"])
assert.deepStrictEqual(M.pathsFromPayload("/a/b.png\nfile:///c%20d/e.txt\n\n/x\u0000y"), ["/a/b.png", "/c d/e.txt"])
assert.deepStrictEqual(M.pathsFromPayload("file://localhost/etc/x"), ["/etc/x"])
assert.deepStrictEqual(M.pathsFromPayload("[oops"), [])
assert.deepStrictEqual(M.pathsFromPayload(""), [])
assert.deepStrictEqual(M.sendArguments(["/a b", "/c"], "abc123", 20), ["send", "/a b", "/c", "--to", "abc123", "--secs", "20", "--json"])
assert.deepStrictEqual(M.sendArguments(["/a"], "", 0), ["send", "/a", "--json"])
assert.strictEqual(M.revealPath(rx.transfers[0]), "/home/rolo/Downloads/a.txt")
assert.strictEqual(M.revealPath(rx.transfers[1]), "")
assert.strictEqual(M.singleFile(["a"]), "a")
assert.strictEqual(M.singleFile(["a", "b"]), null)
console.log("ok")
