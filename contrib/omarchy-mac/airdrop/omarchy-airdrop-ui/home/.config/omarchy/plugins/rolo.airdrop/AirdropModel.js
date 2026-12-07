// Pure helpers for the AirDrop bar widget and panel: parsing and checking what the daemon says, picking what the
// bar shows, and the small formatting rules. Also run under node by tests/test_model.js.
//
// Everything a nearby device sends us (its name, its file names) is attacker-controlled text, so it is cleaned
// here once and the QML always draws it as plain text.

var MAX_NAME = 80
var MAX_FILE = 140
var MAX_ASKS = 5
var MAX_TRANSFERS = 10
var MAX_FILES = 50
var MAX_DEVICES = 40
var MAX_PEERS = 8

// The Hyprland workspace the AirPlay video window opens on (snippets/windows-airdrop-ui.lua names the same one).
var AIRPLAY_WORKSPACE = "AirPlay"

// Nerd Font (Material Design) code points, written as numbers so no tool can strip them from this file.
var GLYPH = {
  laptop: 0xF0322,
  desktop: 0xF01C4,
  phone: 0xF011C,
  tablet: 0xF04F6,
  unknown: 0xF0003,
  upload: 0xF0552,
  download: 0xF01DA,
  folderOpen: 0xF0770,
  file: 0xF0214,
  image: 0xF02E9,
  check: 0xF012C,
  warning: 0xF0026,
  close: 0xF0156,
  refresh: 0xF0450,
  send: 0xF048A,
  clock: 0xF051F,
  stop: 0xF04DB,
  plus: 0xF0415,
  monitor: 0xF0379
}

function glyph(name) {
  var n = GLYPH[name]
  if (n === undefined) return ""
  if (n <= 0xFFFF) return String.fromCharCode(n)
  n -= 0x10000
  return String.fromCharCode(0xD800 + (n >> 10), 0xDC00 + (n & 0x3FF))
}

function cleanText(value, max) {
  var s = value === undefined || value === null ? "" : String(value)
  // Control characters and the bidirectional overrides (which can make a name read backwards).
  s = s.replace(/[\u0000-\u001f\u007f-\u009f​-‏‪-‮⁦-⁩﻿]/g, " ")
  s = s.replace(/\s+/g, " ").trim()
  var limit = max || MAX_NAME
  if (s.length > limit) s = s.substring(0, limit - 1) + "…"
  return s
}

function number(value, fallback) {
  var n = Number(value)
  return isFinite(n) ? n : (fallback === undefined ? 0 : fallback)
}

// An absolute path with no control characters, or "".
function cleanPath(value) {
  var s = typeof value === "string" ? value : ""
  if (s.length === 0 || s.length > 4096 || s.charAt(0) !== "/") return ""
  if (/[\u0000-\u001f\u007f]/.test(s)) return ""
  return s
}

function normalizeAsk(a) {
  if (!a || typeof a !== "object" || typeof a.id !== "string" || a.id === "" || a.id.length > 64) return null
  var files = []
  var list = Array.isArray(a.files) ? a.files : []
  for (var i = 0; i < list.length && i < MAX_FILES; i++) {
    var f = list[i]
    var name = cleanText(f && typeof f === "object" ? f.name : f, MAX_FILE)
    if (name !== "") files.push({ name: name, type: cleanText(f && f.type, 60), size: Math.max(0, number(f && f.size)) })
  }
  return {
    id: a.id,
    sender: cleanText(a.sender, MAX_NAME),
    senderModel: cleanText(a.sender_model, 40),
    files: files,
    fileCount: Math.max(files.length, list.length),
    bytes: Math.max(0, number(a.bytes)),
    expires: Math.max(0, number(a.expires))
  }
}

var TRANSFER_STATES = ["asking", "waiting", "uploading", "done", "declined", "failed"]

function normalizeTransfer(t) {
  if (!t || typeof t !== "object" || typeof t.id !== "string" || t.id === "" || t.id.length > 64) return null
  var files = []
  var list = Array.isArray(t.files) ? t.files : []
  for (var i = 0; i < list.length && i < MAX_FILES; i++) {
    var name = cleanText(list[i], MAX_FILE)
    if (name !== "") files.push(name)
  }
  var saved = []
  var paths = Array.isArray(t.saved) ? t.saved : []
  for (var j = 0; j < paths.length && j < MAX_FILES; j++) {
    var p = cleanPath(paths[j])
    if (p !== "") saved.push(p)
  }
  var progress = t.progress && typeof t.progress === "object" ? t.progress : null
  return {
    id: t.id,
    direction: t.direction === "in" ? "in" : "out",
    peer: cleanText(t.peer, MAX_NAME),
    files: files,
    fileCount: Math.max(files.length, list.length),
    bytes: Math.max(0, number(t.bytes)),
    state: TRANSFER_STATES.indexOf(t.state) >= 0 ? t.state : "failed",
    error: cleanText(t.error, 200),
    saved: saved,
    started: Math.max(0, number(t.started)),
    finished: Math.max(0, number(t.finished)),
    sent: progress ? Math.max(0, number(progress.sent)) : 0,
    total: progress ? Math.max(0, number(progress.total)) : 0
  }
}

var AIRPLAY_STATUS = ["off", "starting", "ready", "streaming"]

// The sender that last asked to connect: {name, model, deviceid} as UxPlay heard it, so as untrusted as a device name.
function normalizeAirplayClient(c) {
  if (!c || typeof c !== "object" || Array.isArray(c)) return null
  var name = cleanText(c.name, MAX_NAME)
  var model = cleanText(c.model, 40)
  var deviceId = cleanText(c.deviceid, 40)
  if (name === "" && model === "" && deviceId === "") return null
  return { name: name, model: model, deviceId: deviceId }
}

// The code a sender types: digits only, or "". A JSON number loses its leading zeros, so it is padded to four.
function cleanPin(value) {
  var s = typeof value === "number" && isFinite(value) && value >= 0 ? ("0000" + Math.floor(value)).slice(-4) : (typeof value === "string" ? value.trim() : "")
  return /^[0-9]{1,8}$/.test(s) ? s : ""
}

// The `airplay` object of state.json (and of `omarchy-airdrop airplay status --json`), or null when the service has
// none (an older service: there is no AirPlay receiver to show).
function normalizeAirplay(a) {
  if (!a || typeof a !== "object" || Array.isArray(a)) return null
  var on = a.mode === "on"
  var status = AIRPLAY_STATUS.indexOf(a.status) >= 0 ? a.status : "starting"
  if (!on) status = "off"
  else if (status === "off") status = "starting"
  var peers = []
  var list = Array.isArray(a.peers) ? a.peers : []
  for (var i = 0; i < list.length && peers.length < MAX_PEERS; i++) {
    var p = list[i]
    if (!p || typeof p !== "object") continue
    peers.push({ addr: cleanText(p.addr, 64), iface: cleanText(p.iface, 16), via: p.via === "awdl" ? "awdl" : "lan" })
  }
  var pin = on ? cleanPin(a.pin) : ""
  var port = Math.floor(number(a.port))
  var idle = Math.floor(number(a.idle_minutes))
  return {
    mode: on ? "on" : "off",
    status: status,
    name: cleanText(a.name, MAX_NAME),
    awdl: on && a.awdl === true,
    lan: on && a.lan === true,
    port: port > 0 && port < 65536 ? port : 0,
    pin: pin,
    pinUntil: pin !== "" ? Math.max(0, number(a.pin_until)) : 0,
    client: on ? normalizeAirplayClient(a.client) : null,
    peers: peers,
    since: on ? Math.max(0, number(a.since)) : 0,
    idleMinutes: on && idle > 0 ? idle : 0,
    idleUntil: on ? Math.max(0, number(a.idle_until)) : 0,
    error: cleanText(a.error, 200)
  }
}

// state.json (DAEMON-API.md section 1), or null when it is missing or not an object.
function parseState(raw) {
  var obj
  try { obj = JSON.parse(raw) } catch (e) { return null }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null
  var asks = []
  var pending = Array.isArray(obj.pending_asks) ? obj.pending_asks : []
  for (var i = 0; i < pending.length && asks.length < MAX_ASKS; i++) {
    var ask = normalizeAsk(pending[i])
    if (ask) asks.push(ask)
  }
  var transfers = []
  var done = Array.isArray(obj.transfers) ? obj.transfers : []
  for (var j = 0; j < done.length && transfers.length < MAX_TRANSFERS; j++) {
    var tr = normalizeTransfer(done[j])
    if (tr) transfers.push(tr)
  }
  var until = number(obj.receive_until)
  var mode = obj.mode === "receive" ? "receive" : "off"
  var awdl = ["down", "starting", "up", "stopping", "error"].indexOf(obj.awdl) >= 0 ? obj.awdl : "down"
  var busy = ["sending", "receiving", "scanning"].indexOf(obj.busy) >= 0 ? obj.busy : ""
  return {
    version: number(obj.version, 1),
    mode: mode,
    receiveUntil: mode === "receive" && until > 0 ? until : 0,
    awdl: awdl,
    backend: cleanText(obj.backend, 20),
    busy: busy,
    name: cleanText(obj.name, MAX_NAME),
    contactsOnly: cleanText(obj.contacts_only, 20),
    error: cleanText(obj.error, 200),
    asks: asks,
    transfers: transfers,
    airplay: normalizeAirplay(obj.airplay),
    updated: number(obj.updated)
  }
}

// Whole seconds of receive mode left; 0 when it is off or has run out.
function secondsLeft(state, nowSec) {
  if (!state || state.mode !== "receive" || !(state.receiveUntil > 0)) return 0
  return Math.max(0, Math.ceil(state.receiveUntil - nowSec))
}

function formatCountdown(seconds) {
  var s = Math.max(0, Math.floor(Number(seconds) || 0))
  var m = Math.floor(s / 60)
  var r = s % 60
  return m + ":" + (r < 10 ? "0" : "") + r
}

// What the AirPlay receiver row says. input: { airplay (parseState's, or null), desired (-1 follow the service, 0 off,
// 1 on), nowSec, error (what the last `airplay on|off` said when it failed) }. Returns
//   supported  false when the service has no AirPlay receiver (the row is not drawn)
//   on         the switch
//   view       unsupported | off | starting | ready | streaming
//   where      both | awdl | lan | none: how senders can find us (peer-to-peer, the LAN), while on
//   name       what senders see; client who is connecting or mirroring, "" when unknown; pin the code to type, "" when none
//   pinLeft    whole seconds the code is good for (0 when the service gave no end)
//   error      the failed command's message, else the one the service reports
function airplayView(input) {
  var i = input || {}
  var ap = i.airplay
  var none = { supported: false, on: false, view: "unsupported", where: "none", name: "", client: "", pin: "", pinLeft: 0, error: "" }
  if (!ap) return none
  var desired = i.desired === 0 || i.desired === 1 ? i.desired : -1
  var on = desired === 1 || (desired !== 0 && ap.mode === "on")
  var live = on && ap.mode === "on"
  var view = !on ? "off" : (live ? ap.status : "starting")
  var now = number(i.nowSec, 0)
  var pin = live && ap.pin !== "" && !(ap.pinUntil > 0 && now >= ap.pinUntil) ? ap.pin : ""
  var where = "none"
  if (live && ap.awdl && ap.lan) where = "both"
  else if (live && ap.awdl) where = "awdl"
  else if (live && ap.lan) where = "lan"
  var error = cleanText(i.error, 200)
  if (error === "") error = ap.error
  return {
    supported: true,
    on: on,
    view: view,
    where: where,
    name: ap.name,
    client: live && ap.client ? ap.client.name : "",
    pin: pin,
    pinLeft: pin !== "" && ap.pinUntil > 0 ? Math.max(0, Math.ceil(ap.pinUntil - now)) : 0,
    error: error
  }
}

// What the bar draws. input: { hasState, state, desired (-1 follow the daemon, 0 off, 1 receiving), seconds, sending,
// scanning, sentFraction, airplay (airplayView's) }. view is the icon's look, label the text beside it, attention the
// badge, airplay the small mark that says the AirPlay receiver is on ("" | on | streaming).
function barView(input) {
  var i = input || {}
  var st = i.state
  if (!i.hasState || !st) return { view: "unavailable", label: "", attention: "", airplay: "" }

  var receiving = i.desired === 1 || (i.desired !== 0 && st.mode === "receive" && (i.seconds > 0 || !(st.receiveUntil > 0)))
  var busy = st.busy
  if (!busy) busy = i.sending ? "sending" : (i.scanning ? "scanning" : "")

  var attention = ""
  if (st.asks && st.asks.length > 0) attention = "ask"
  else if (st.awdl === "error" || st.error !== "") attention = "error"

  var view = "off"
  var label = ""
  var fraction = Number(i.sentFraction)
  var percent = fraction >= 0 && fraction <= 1 ? Math.round(fraction * 100) + "%" : ""
  if (busy === "sending") { view = "sending"; label = percent }
  else if (busy === "receiving") { view = "incoming"; label = percent }
  else if (busy === "scanning") { view = "scanning" }
  else if (receiving) { view = "receiving"; label = i.seconds > 0 ? formatCountdown(i.seconds) : "" }

  // A busy radio during receive mode still counts down.
  if (receiving && label === "" && i.seconds > 0) label = formatCountdown(i.seconds)
  var air = i.airplay && i.airplay.supported && i.airplay.on ? (i.airplay.view === "streaming" ? "streaming" : "on") : ""
  return { view: view, label: label, attention: attention, receiving: receiving, airplay: air }
}

function formatBytes(bytes, formatNumber) {
  var n = Number(bytes)
  if (!isFinite(n) || n < 0) return ""
  var fmt = formatNumber || function(v, d) { return v.toFixed(d) }
  if (n < 1000) return fmt(n, 0) + " B"
  var units = ["kB", "MB", "GB", "TB"]
  var v = n / 1000
  var u = 0
  while (v >= 1000 && u < units.length - 1) { v /= 1000; u++ }
  return fmt(v, v < 10 ? 1 : 0) + " " + units[u]
}

// "photo.heic", or null when there are several (the caller says "3 files").
function singleFile(files) {
  return files && files.length === 1 ? files[0] : null
}

// A device from `omarchy-airdrop devices --json` (DAEMON-API.md section 2).
function normalizeDevice(d) {
  if (!d || typeof d !== "object") return null
  var id = typeof d.id === "string" ? d.id : (d.id === undefined || d.id === null ? "" : String(d.id))
  if (id === "" || id.length > 64) return null
  var kind = ["mac", "iphone", "ipad"].indexOf(d.kind) >= 0 ? d.kind : "unknown"
  var name = cleanText(d.name, MAX_NAME)
  return { id: id, name: name === "" ? id : name, model: cleanText(d.model, 40), kind: kind }
}

function normalizeDevices(list) {
  var out = []
  var src = Array.isArray(list) ? list : []
  for (var i = 0; i < src.length && out.length < MAX_DEVICES; i++) {
    var d = normalizeDevice(src[i])
    if (d) out.push(d)
  }
  var rank = { iphone: 0, ipad: 1, mac: 2, unknown: 3 }
  return out.map(function(d, idx) { return { d: d, idx: idx } }).sort(function(a, b) {
    var r = rank[a.d.kind] - rank[b.d.kind]
    if (r !== 0) return r
    var n = a.d.name.localeCompare(b.d.name)
    return n !== 0 ? n : a.idx - b.idx
  }).map(function(x) { return x.d })
}

// Which glyph stands for a device. A Mac's own name says whether it is a laptop or a desktop.
function deviceGlyph(device) {
  var d = device || {}
  if (d.kind === "iphone") return glyph("phone")
  if (d.kind === "ipad") return glyph("tablet")
  if (d.kind === "mac") {
    var text = String(d.name || "") + " " + String(d.model || "")
    if (/MacBook/i.test(text)) return glyph("laptop")
    if (/iMac|Mac ?Studio|Mac ?mini|Mac ?Pro|Macmini|Studio|mini/i.test(text)) return glyph("desktop")
    return glyph("laptop")
  }
  return glyph("unknown")
}

// One progress line from `omarchy-airdrop send --json`, or null for anything that is not an event.
function parseEvent(line) {
  var s = String(line || "").trim()
  if (s === "" || s.charAt(0) !== "{") return null
  var obj
  try { obj = JSON.parse(s) } catch (e) { return null }
  if (!obj || typeof obj !== "object") return null
  if (obj.event === "progress") {
    var phase = ["discover", "ask", "upload", "done", "failed"].indexOf(obj.phase) >= 0 ? obj.phase : ""
    return { kind: "progress", phase: phase, detail: cleanText(obj.detail, 160), sent: Math.max(0, number(obj.sent)), total: Math.max(0, number(obj.total)) }
  }
  if (obj.ok === true || obj.ok === false) {
    return { kind: "result", ok: obj.ok === true, error: cleanText(obj.error, 200), transfer: obj.transfer ? normalizeTransfer(obj.transfer) : null }
  }
  return null
}

// Paths from an IPC payload: a JSON array of strings, or one path or file:// URI per line.
function pathsFromPayload(text) {
  var raw = String(text || "").trim()
  var items = []
  if (raw.charAt(0) === "[") {
    try { items = JSON.parse(raw) } catch (e) { items = [] }
    if (!Array.isArray(items)) items = []
  } else {
    items = raw.split("\n")
  }
  var out = []
  for (var i = 0; i < items.length && out.length < MAX_FILES; i++) {
    var s = typeof items[i] === "string" ? items[i].trim() : ""
    if (s.indexOf("file://") === 0) {
      s = s.substring(7)
      if (s.charAt(0) !== "/") s = s.substring(s.indexOf("/"))
      try { s = decodeURIComponent(s) } catch (e2) { s = "" }
    }
    var p = cleanPath(s)
    if (p !== "") out.push(p)
  }
  return out
}

// The argument list for `omarchy-airdrop send`; files must already be absolute paths.
function sendArguments(files, deviceId, secs) {
  var args = ["send"]
  for (var i = 0; i < files.length; i++) args.push(files[i])
  if (deviceId) { args.push("--to"); args.push(String(deviceId)) }
  if (secs > 0) { args.push("--secs"); args.push(String(Math.round(secs))) }
  args.push("--json")
  return args
}

// The command that takes the desktop to the workspace the AirPlay video window opens on (a Lua expression for Hyprland).
function showAirplayArguments() {
  return ["hyprctl", "dispatch", "hl.dsp.focus({ workspace = \"name:" + AIRPLAY_WORKSPACE + "\" })"]
}

// Where a row's "Show in folder" goes: the first saved file.
function revealPath(transfer) {
  return transfer && transfer.saved && transfer.saved.length > 0 ? transfer.saved[0] : ""
}

if (typeof module !== "undefined") {
  module.exports = {
    glyph: glyph,
    cleanText: cleanText,
    cleanPath: cleanPath,
    parseState: parseState,
    normalizeAirplay: normalizeAirplay,
    cleanPin: cleanPin,
    airplayView: airplayView,
    showAirplayArguments: showAirplayArguments,
    secondsLeft: secondsLeft,
    formatCountdown: formatCountdown,
    barView: barView,
    formatBytes: formatBytes,
    singleFile: singleFile,
    normalizeDevice: normalizeDevice,
    normalizeDevices: normalizeDevices,
    deviceGlyph: deviceGlyph,
    parseEvent: parseEvent,
    pathsFromPayload: pathsFromPayload,
    sendArguments: sendArguments,
    revealPath: revealPath
  }
}
