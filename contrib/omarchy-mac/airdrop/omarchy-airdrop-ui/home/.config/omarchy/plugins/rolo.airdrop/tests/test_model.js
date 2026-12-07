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
assert.deepStrictEqual(M.barView({ hasState: false }), { view: "unavailable", label: "", attention: "" })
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
