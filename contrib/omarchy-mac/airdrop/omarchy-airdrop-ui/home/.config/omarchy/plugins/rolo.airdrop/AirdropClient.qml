import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import "AirdropModel.js" as Model

// The one place that talks to the AirDrop service (DAEMON-API.md). The panel and the bar icon only read the
// properties and call the functions here, so a change in the service's interface is a change in this file.
//
//   state    /run/omarchy-airdrop/state.json, watched (the daemon rewrites it atomically on every change)
//   actions  the `omarchy-airdrop` CLI: receive on|off, airplay on|off, devices --json, send --json, accept, decline
//
// backend "stub" points both at tools/omarchy-airdrop-stub (no radio) for trying the widget without the service.
Item {
  id: root
  visible: false
  width: 0
  height: 0

  // ---- settings, from the bar entry in shell.json
  property string backendSetting: "auto"        // auto | daemon | stub
  property string cliSetting: ""                // an `omarchy-airdrop` elsewhere than /usr/local/bin
  property int receiveMinutes: 10
  property var strings: null                    // Commons.Translations of the plugin
  property bool panelOpen: false

  readonly property string pluginDir: String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "").replace(/\/+$/, "")
  readonly property string runtimeDir: Quickshell.env("XDG_RUNTIME_DIR") || ""
  readonly property string stubCli: pluginDir + "/stub/omarchy-airdrop-stub"
  readonly property string daemonCli: cliSetting !== "" ? cliSetting : "/usr/local/bin/omarchy-airdrop"
  readonly property string backend: backendSetting === "stub" ? "stub" : "daemon"
  readonly property string statePath: backend === "stub"
    ? runtimeDir + "/omarchy-airdrop-ui-stub/state.json"
    : "/run/omarchy-airdrop/state.json"

  // ---- the daemon's state
  readonly property var parsed: Model.parseState(stateFile.text)
  readonly property bool hasState: parsed !== null
  readonly property var snap: parsed !== null ? parsed : Model.parseState("{}")
  property double nowSec: Date.now() / 1000
  readonly property int secondsLeft: Model.secondsLeft(parsed, nowSec)
  // The switch follows the click at once (-1 = follow the daemon, 0 = off, 1 = receiving).
  property int desired: -1
  readonly property bool receiving: desired === 1
    || (desired !== 0 && hasState && snap.mode === "receive" && (secondsLeft > 0 || snap.receiveUntil <= 0))
  readonly property string deviceName: snap.name !== "" ? snap.name : "m5pro Linux"
  readonly property var asks: snap.asks.filter(function(a) { return !hidden[a.id] })
  readonly property var transfers: snap.transfers
  property var hidden: ({})

  // ---- the AirPlay receiver (UxPlay): the same switch-follows-the-click rule (-1 follow the service, 0 off, 1 on)
  property int desiredAirplay: -1
  property string airplayError: ""
  property bool airplayWantOn: false
  readonly property var airplayRaw: snap.airplay
  readonly property bool airplaySupported: hasState && airplayRaw !== null
  readonly property var airplayState: Model.airplayView({
    airplay: hasState ? airplayRaw : null, desired: desiredAirplay, nowSec: nowSec, error: airplayError
  })
  readonly property bool airplayOn: airplayState.on

  // ---- devices found by the last scan
  property var devices: []
  property double devicesAt: 0
  readonly property bool scanning: scanProc.running
  property string scanError: ""

  // ---- the send in flight, if any
  readonly property bool sending: sendProc.running
  property var sendDevice: null
  property var sendFiles: []
  property var sendProgress: ({ phase: "", detail: "", sent: 0, total: 0 })
  property string sendError: ""
  readonly property real sendFraction: {
    var p = sendProgress
    if (sending && p.phase === "upload" && p.total > 0) return Math.min(1, p.sent / p.total)
    var t = snap.transfers.length > 0 ? snap.transfers[0] : null
    if (t && t.state === "uploading" && t.total > 0) return Math.min(1, t.sent / t.total)
    return -1
  }

  // ---- what the bar and the panel show
  readonly property var barState: Model.barView({
    hasState: hasState, state: parsed, desired: desired, seconds: secondsLeft,
    sending: sending, scanning: scanning, sentFraction: sendFraction, airplay: airplayState
  })
  readonly property bool busy: receiveProc.running
  property string actionError: ""

  signal sendFinished(bool ok, string deviceName, int count, string error)

  function t(key, fallback) { return strings ? strings.t(key, fallback) : (fallback !== undefined ? fallback : key) }

  function cli(args) {
    return (backend === "stub" ? ["python3", stubCli] : [daemonCli]).concat(args)
  }

  function refresh() {
    stateFile.reread()
    nowSec = Date.now() / 1000
  }

  // ---- receive (Everyone, timed)
  function setReceive(on) {
    if (receiveProc.running) return
    actionError = ""
    desired = on ? 1 : 0
    settleTimer.restart()
    receiveProc.command = cli(on ? ["receive", "on", "--minutes", String(receiveMinutes)] : ["receive", "off"])
    receiveProc.running = true
  }

  function toggleReceive() { setReceive(!receiving) }

  // ---- AirPlay receiver (iPhones and Macs mirror their screen here)
  function setAirplay(on) {
    if (airplayProc.running || !airplaySupported) return
    airplayError = ""
    airplayWantOn = on
    desiredAirplay = on ? 1 : 0
    airplaySettleTimer.restart()
    airplayProc.command = cli(["airplay", on ? "on" : "off"])
    airplayProc.running = true
  }

  function toggleAirplay() { setAirplay(!airplayOn) }

  // The mirror's window opens on its own workspace without taking you there: this goes there.
  function showAirplay() {
    Quickshell.execDetached(Model.showAirplayArguments())
  }

  // ---- nearby devices
  function scan(secs) {
    if (scanProc.running) return
    scanError = ""
    scanProc.command = cli(["devices", "--secs", String(secs > 0 ? secs : 8), "--json"])
    scanProc.running = true
  }

  // ---- send files to one device
  function send(files, device) {
    var list = []
    for (var i = 0; i < files.length; i++) {
      var p = Model.cleanPath(files[i])
      if (p !== "") list.push(p)
    }
    if (sendProc.running || list.length === 0) return false
    sendFiles = list
    sendDevice = device || null
    sendError = ""
    sendResultOk = false
    sendErrBuffer = ""
    sendProgress = ({ phase: "discover", detail: "", sent: 0, total: 0 })
    sendProc.command = cli(Model.sendArguments(list, device ? device.id : "", 25))
    sendProc.running = true
    return true
  }

  property bool sendResultOk: false
  property string sendErrBuffer: ""

  // ---- incoming asks
  function answer(id, accept) {
    var h = {}
    for (var k in hidden) h[k] = true
    h[id] = true
    hidden = h
    Quickshell.execDetached(cli([accept ? "accept" : "decline", id]))
  }

  // ---- files
  function showInFolder(path) {
    if (Model.cleanPath(path) !== "") Quickshell.execDetached(["omarchy-airdrop-show-in-folder", path])
  }

  function describeError(code, text) {
    if (code === 3 || code === 127) return t("error.notRunning")
    var clean = Model.cleanText(text, 160)
    return clean !== "" ? clean : t("error.failed")
  }

  // "Could not start AirPlay: UxPlay is not installed" from the CLI's "failed: UxPlay is not installed".
  function airplayFailure(code, text) {
    var reason = describeError(code, text)
    if (code === 3 || code === 127 || Model.cleanText(text, 160) === "") return reason
    return t(airplayWantOn ? "airplay.startFailed" : "airplay.stopFailed").arg(reason.replace(/^failed:\s*/i, ""))
  }

  function notify(headline, body, urgency) {
    var args = ["omarchy-notification-send", "-g", Model.glyph("send"), "-u", urgency || "low", headline]
    if (body) args.push(body)
    Quickshell.execDetached(args)
  }

  Component.onCompleted: refresh()
  // Devices found through one service say nothing about another.
  onBackendChanged: { devices = []; devicesAt = 0; scanError = ""; actionError = ""; airplayError = ""; desiredAirplay = -1 }
  onPanelOpenChanged: if (panelOpen) refresh()
  // A new state answers the question the switch was waiting on.
  onParsedChanged: {
    if (desired === 1 && parsed && parsed.mode === "receive") desired = -1
    else if (desired === 0 && parsed && parsed.mode === "off") desired = -1
    var ap = parsed ? parsed.airplay : null
    if (desiredAirplay === 1 && ap && ap.mode === "on") desiredAirplay = -1
    else if (desiredAirplay === 0 && ap && ap.mode === "off") desiredAirplay = -1
    // Whatever the last try said no longer applies once the service is running it.
    if (ap && ap.mode === "on" && !airplayProc.running) airplayError = ""
  }

  // The file is rewritten by replacement, which can drop the watch, and the daemon may start after the shell does.
  WatchedFile { id: stateFile; path: root.statePath }

  Timer {
    // Only while the daemon has not shown up: nothing else polls.
    interval: 3000
    running: !root.hasState
    repeat: true
    onTriggered: root.refresh()
  }

  Timer {
    // The countdown, and the end of a code the sender has to type.
    interval: 1000
    running: root.receiving || root.sending || (root.airplayState.pin !== "" && root.airplayState.pinLeft > 0)
    repeat: true
    onTriggered: root.nowSec = Date.now() / 1000
  }

  Timer {
    id: settleTimer
    interval: 5000
    onTriggered: root.desired = -1
  }

  Timer {
    // Starting UxPlay takes a few seconds, so the switch gets longer to hear back than Receive's.
    id: airplaySettleTimer
    interval: 15000
    onTriggered: root.desiredAirplay = -1
  }

  Process {
    id: receiveProc
    stdout: StdioCollector { id: receiveOut; waitForEnd: true }
    stderr: StdioCollector { id: receiveErr; waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) {
        root.desired = -1
        root.actionError = root.describeError(exitCode, receiveErr.text !== "" ? receiveErr.text : receiveOut.text)
      }
      root.refresh()
    }
  }

  Process {
    // `airplay on` returns once UxPlay answers (a few seconds); a failure comes back as "failed: REASON" on stderr.
    id: airplayProc
    stdout: StdioCollector { id: airplayOut; waitForEnd: true }
    stderr: StdioCollector { id: airplayErr; waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) {
        root.desiredAirplay = -1
        root.airplayError = root.airplayFailure(exitCode, airplayErr.text !== "" ? airplayErr.text : airplayOut.text)
      }
      root.refresh()
    }
  }

  Process {
    id: scanProc
    stdout: StdioCollector { id: scanOut; waitForEnd: true }
    stderr: StdioCollector { id: scanErr; waitForEnd: true }
    onExited: function(exitCode) {
      if (exitCode !== 0) {
        root.scanError = root.describeError(exitCode, scanErr.text)
        return
      }
      try {
        root.devices = Model.normalizeDevices(JSON.parse(scanOut.text))
        root.devicesAt = Date.now() / 1000
      } catch (e) {
        root.scanError = root.t("error.failed")
      }
    }
  }

  Process {
    id: sendProc
    stdout: SplitParser {
      onRead: function(line) {
        var ev = Model.parseEvent(line)
        if (!ev) return
        if (ev.kind === "progress") {
          root.sendProgress = ({ phase: ev.phase, detail: ev.detail, sent: ev.sent, total: ev.total })
        } else if (ev.kind === "result") {
          root.sendResultOk = ev.ok
          if (!ev.ok) root.sendError = ev.error
        }
      }
    }
    stderr: SplitParser {
      onRead: function(line) { root.sendErrBuffer = Model.cleanText(line, 200) }
    }
    onExited: function(exitCode) {
      var ok = exitCode === 0 && (root.sendResultOk || root.sendError === "")
      var err = ok ? "" : root.describeError(exitCode, root.sendError !== "" ? root.sendError : root.sendErrBuffer)
      root.sendError = err
      var name = root.sendDevice ? root.sendDevice.name : ""
      var count = root.sendFiles.length
      root.sendProgress = ({ phase: ok ? "done" : "failed", detail: "", sent: 0, total: 0 })
      root.sendFinished(ok, name, count, err)
      if (ok) root.notify(root.t("notify.sent"), name !== "" ? root.t("notify.sentTo").arg(name) : "", "low")
      else root.notify(root.t("notify.failed"), err, "normal")
      root.refresh()
    }
  }
}
