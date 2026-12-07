import QtQuick
import QtQuick.Controls
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "AirdropModel.js" as Model

// AirDrop in the bar. The icon shows off / receiving (with the time left) / sending / receiving a file, with a small
// triangle in the corner while the AirPlay receiver is on; the panel turns receiving on for ten minutes (Everyone),
// turns the AirPlay receiver on (iPhones and Macs mirror their screen here, with the code they have to type), lists
// nearby devices, sends files, answers "wants to send" requests and keeps the recent transfers. Everything the
// service does goes through AirdropClient.qml.
//
//   click        open the panel
//   right-click  receive on / off
//   middle-click send a file
//   keys         j/k move, Enter does, t receive, p AirPlay receiver, r look for devices, s send a file, a accept,
//                x decline, Esc close
//   IPC          omarchy-shell rolo.airdrop open | close | toggle | receive on|off|toggle | status | scan
//                omarchy-shell rolo.airdrop airplay on|off|toggle|status
//                omarchy-shell rolo.airdrop sendFiles '<paths as JSON, or one per line>'
//                omarchy-shell rolo.airdrop activate <row>      (toggle, scan, device:ID, ...: what Enter does on that row)
Panel {
  id: root
  moduleName: "rolo.airdrop"
  ipcTarget: "rolo.airdrop"
  manageIpc: false

  readonly property color fg: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(fg, 1.5)
  readonly property color urgent: bar ? bar.urgent : Commons.Color.urgent
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  readonly property int receiveMinutes: intSetting("receiveMinutes", 10, 1, 60)
  // never | receiving | always: when opening the panel starts a look for devices. The radio is only used when asked.
  readonly property string scanOnOpen: String(setting("scanOnOpen", "receiving"))

  readonly property var view: client.barState
  readonly property bool unavailable: !client.hasState
  readonly property var air: client.airplayState

  // Files picked, waiting for a device to be chosen.
  property var pendingFiles: []
  readonly property bool choosing: pendingFiles.length > 0
  property var pickTarget: null

  // One keyboard cursor over the rows, by key, so it follows a row when the list changes.
  property string cursorKey: ""
  property bool cursorActive: false

  function intSetting(name, fallback, min, max) {
    var n = parseInt(String(setting(name, fallback)), 10)
    if (!isFinite(n)) n = fallback
    return Math.max(min, Math.min(max, n))
  }

  readonly property var panelFlick: panel.loadedContent ? panel.loadedContent.panelFlick : null

  // ---------------------------------------------------------------- text
  readonly property string sendName: client.sendDevice ? client.sendDevice.name : ""

  readonly property string statusText: {
    if (unavailable) return lang.t("status.unavailable")
    if (client.asks.length > 0 && view.view === "off") return lang.t("status.asking")
    switch (view.view) {
    case "sending": {
      var p = client.sendProgress
      var name = sendName !== "" ? sendName : lang.t("device.unknown")
      if (p.phase === "discover") return lang.t("status.discover").arg(name)
      if (p.phase === "ask") return lang.t("status.ask").arg(name)
      if (p.phase === "upload") return lang.t("status.upload").arg(name) + (view.label !== "" ? " · " + view.label : "")
      return lang.t("status.sending")
    }
    case "incoming": return lang.t("status.incoming") + (view.label !== "" ? " · " + view.label : "")
    case "scanning": return lang.t("status.scanning")
    case "receiving":
      return view.label !== "" ? lang.t("status.receiving").arg(view.label) : lang.t("status.receivingOpen")
    default: return choosing ? lang.t("status.choosing") : lang.t("status.off")
    }
  }

  readonly property string tooltip: {
    var base
    if (unavailable) base = lang.t("tooltip.unavailable")
    else if (view.view === "receiving") base = lang.t("tooltip.receiving").arg(view.label)
    else base = lang.t("tooltip." + view.view, lang.t("tooltip.off"))
    if (view.airplay === "streaming") base += "\n" + lang.t("tooltip.airplayStreaming").arg(airClient)
    else if (view.airplay === "on") base += "\n" + lang.t("tooltip.airplayOn")
    return base
  }

  // Who is mirroring: the sender's name, or "a device" when the service has not heard one.
  readonly property string airClient: air.client !== "" ? air.client : lang.t("airplay.aDevice")

  // The AirPlay row's status line.
  readonly property string airplayText: {
    var name = air.name !== "" ? air.name : client.deviceName
    switch (air.view) {
    case "starting": return lang.t("airplay.starting")
    case "ready": return lang.t("airplay.ready." + air.where, lang.t("airplay.ready.none")).arg(name)
    case "streaming": return lang.t("airplay.streaming").arg(airClient)
    default: return lang.t("airplay.hintOff")
    }
  }

  function filesText(files, count) {
    var n = count > 0 ? count : (files ? files.length : 0)
    var one = Model.singleFile(files)
    if (n === 1 && one !== null) return one
    if (files && files.length > 0 && n > 1)
      return lang.tn("files.more", n - 1).arg(files[0]).arg(Commons.I18n.formatNumber(n - 1))
    return lang.tn("files.count", n).arg(Commons.I18n.formatNumber(n))
  }

  function baseName(path) {
    var s = String(path || "")
    return s.substring(s.lastIndexOf("/") + 1)
  }

  function deviceKindText(device) {
    return lang.t("device." + (device && device.kind ? device.kind : "unknown"))
  }

  // ---------------------------------------------------------------- the cursor
  readonly property var navKeys: {
    var keys = ["toggle"]
    if (!unavailable && client.receiving) keys.push("restart")
    if (air.supported) {
      keys.push("airplay")
      if (air.view === "streaming") keys.push("airshow")
    }
    for (var a = 0; a < client.asks.length; a++) keys.push("ask:" + client.asks[a].id)
    if (!unavailable) {
      keys.push("scan")
      for (var d = 0; d < client.devices.length; d++) keys.push("device:" + client.devices[d].id)
      keys.push(choosing ? "cancel" : "send")
      var shown = Math.min(client.transfers.length, 6)
      for (var r = 0; r < shown; r++) {
        if (Model.revealPath(client.transfers[r]) !== "") keys.push("recent:" + client.transfers[r].id)
      }
    }
    return keys
  }

  function setCursor(key) {
    cursorActive = true
    cursorKey = key
  }

  function moveCursor(dy) {
    var keys = navKeys
    if (!cursorActive) {
      cursorActive = true
      if (keys.indexOf(cursorKey) < 0) cursorKey = keys[0]
      return
    }
    var i = keys.indexOf(cursorKey)
    if (i < 0) i = 0
    i = Math.max(0, Math.min(keys.length - 1, i + dy))
    cursorKey = keys[i]
  }

  function keyId(key) { return key.substring(key.indexOf(":") + 1) }

  function deviceById(id) {
    for (var i = 0; i < client.devices.length; i++) if (client.devices[i].id === id) return client.devices[i]
    return null
  }

  function transferById(id) {
    for (var i = 0; i < client.transfers.length; i++) if (client.transfers[i].id === id) return client.transfers[i]
    return null
  }

  function activate(key) {
    if (key === "toggle") client.toggleReceive()
    else if (key === "restart") client.setReceive(true)
    else if (key === "airplay") client.toggleAirplay()
    else if (key === "airshow") { client.showAirplay(); close() }
    else if (key === "scan") scan()
    else if (key === "send") pickFiles(null)
    else if (key === "cancel") pendingFiles = []
    else if (key.indexOf("ask:") === 0) client.answer(keyId(key), true)
    else if (key.indexOf("device:") === 0) sendTo(deviceById(keyId(key)))
    else if (key.indexOf("recent:") === 0) client.showInFolder(Model.revealPath(transferById(keyId(key))))
  }

  function declineCursorAsk() {
    if (cursorKey.indexOf("ask:") === 0) client.answer(keyId(cursorKey), false)
    else if (client.asks.length > 0) client.answer(client.asks[0].id, false)
  }

  function scrollItemIntoView(item) {
    if (!panelFlick || !item) return
    Qt.callLater(function() {
      if (!item || !panelFlick) return
      var margin = Style.space(6)
      var top = item.mapToItem(panelFlick.contentItem, 0, 0).y
      var bottom = top + item.height
      var viewTop = panelFlick.contentY
      var viewBottom = viewTop + panelFlick.height
      var maxY = Math.max(0, panelFlick.contentHeight - panelFlick.height)
      if (top < viewTop + margin) panelFlick.contentY = Math.max(0, top - margin)
      else if (bottom > viewBottom - margin) panelFlick.contentY = Math.min(maxY, bottom + margin - panelFlick.height)
    })
  }

  // ---------------------------------------------------------------- doing things
  function scan() {
    if (!unavailable) client.scan(8)
  }

  function maybeScan() {
    if (unavailable || client.scanning || client.sending) return
    var fresh = client.devicesAt > 0 && Date.now() / 1000 - client.devicesAt < 20
    if (fresh) return
    if (choosing || scanOnOpen === "always" || (scanOnOpen === "receiving" && client.receiving)) scan()
  }

  // Pick files, then send them to `device`, or (null) to whichever device is chosen next in the panel.
  function pickFiles(device) {
    if (pickProc.running) return
    pickTarget = device
    close()
    pickProc.running = true
  }

  function sendTo(device) {
    if (!device || client.sending) return
    if (choosing) {
      client.send(pendingFiles, device)
      pendingFiles = []
    } else {
      pickFiles(device)
    }
  }

  function offerFiles(paths) {
    if (!paths || paths.length === 0) return false
    pendingFiles = paths
    cursorKey = ""
    open()
    return true
  }

  function summary() {
    // Answers the IPC status call, so it stays English.  // i18n: ignore
    if (unavailable) return "unavailable"
    return view.view + (view.label !== "" ? " " + view.label : "")
  }

  onOpenedChanged: {
    client.panelOpen = opened
    if (opened) {
      cursorActive = false
      cursorKey = navKeys[0]
      if (panelFlick) panelFlick.contentY = 0
      maybeScan()
      Qt.callLater(function() { if (panel.loadedContent) panel.loadedContent.forceActiveFocus() })
    } else if (!pickProc.running) {
      pendingFiles = []
    }
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  Commons.Translations { id: lang; directory: Qt.resolvedUrl("i18n") }

  AirdropClient {
    id: client
    strings: lang
    backendSetting: String(root.setting("backend", "auto"))
    cliSetting: String(root.setting("cli", ""))
    receiveMinutes: root.receiveMinutes
  }

  Connections {
    target: client
    function onSendFinished(ok, deviceName, count, error) {
      if (!ok) root.actionNote = lang.t("send.failed").arg(error)
      else root.actionNote = lang.t("send.done").arg(deviceName !== "" ? deviceName : lang.t("device.unknown"))
      noteTimer.restart()
    }
  }

  property string actionNote: ""
  Timer { id: noteTimer; interval: 8000; onTriggered: root.actionNote = "" }

  Process {
    id: pickProc
    command: ["omarchy-file-select", "--title", lang.t("send.pickTitle"), "--multiple"]
    stdout: StdioCollector { id: pickOut; waitForEnd: true }
    onExited: function(exitCode) {
      var paths = Model.pathsFromPayload(pickOut.text)
      if (exitCode === 0 && paths.length > 0) {
        if (root.pickTarget) {
          // Back to the panel, which shows the progress.
          root.open()
          client.send(paths, root.pickTarget)
        } else {
          root.offerFiles(paths)
        }
      } else if (exitCode > 1) {
        client.notify(lang.t("notify.failed"), lang.t("send.chooserFailed"), "normal")
      }
      root.pickTarget = null
    }
  }

  ShellIpc {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function scan(): string { root.scan(); return "ok" }
    function status(): string { return root.summary() }
    function receive(mode: string): string {
      if (mode === "toggle") client.toggleReceive()
      else if (mode === "on" || mode === "off") client.setReceive(mode === "on")
      else return "usage: receive on|off|toggle"  // i18n: ignore
      return "ok"
    }
    function airplay(mode: string): string {
      if (mode === "status") return root.air.view + (root.air.pin !== "" ? " code " + root.air.pin : "") + (root.air.client !== "" ? " " + root.air.client : "")  // i18n: ignore
      if (!root.air.supported) return "unsupported"  // i18n: ignore
      if (mode === "toggle") client.toggleAirplay()
      else if (mode === "on" || mode === "off") client.setAirplay(mode === "on")
      else return "usage: airplay on|off|toggle|status"  // i18n: ignore
      return "ok"
    }
    // The same as choosing that row in the panel: toggle, restart, airplay, airshow, scan, send, cancel, device:ID, ask:ID, recent:ID.
    function activate(key: string): string {
      if (!/^[a-z]+(:[A-Za-z0-9_-]{1,64})?$/.test(key)) return "bad key"  // i18n: ignore
      root.activate(key)
      return "ok"
    }
    function sendFiles(payload: string): string {
      var paths = Model.pathsFromPayload(payload)
      if (!root.offerFiles(paths)) return "no files"  // i18n: ignore
      return "ok"
    }
  }

  // ---------------------------------------------------------------- the bar icon
  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    labelText: root.view.label
    tooltipText: root.tooltip + "\n" + lang.t("tooltip.hint")
    iconComponent: Component {
      AirDropIcon {
        iconSize: button.iconSize
        look: root.view.view
        badge: root.view.attention
        airplay: root.view.airplay
        color: root.view.view === "receiving" ? Commons.Color.accent : root.barForeground
        badgeColor: root.urgent
        badgeRing: root.bar ? root.bar.background : Commons.Color.background
        opacity: root.view.view === "off" ? 0.62 : (root.view.view === "unavailable" ? 0.4 : 1.0)
      }
    }
    onPressed: function(b) {
      if (b === Qt.RightButton) client.toggleReceive()
      else if (b === Qt.MiddleButton) root.pickFiles(null)
      else root.toggle()
    }
  }

  // ---------------------------------------------------------------- the panel
  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(900))

    content: PanelKeyCatcher {
      id: keyCatcher
      property alias panelFlick: flick
      implicitHeight: column.implicitHeight
      anchors.fill: parent
      onMoveRequested: function(dx, dy) { if (dy !== 0) root.moveCursor(dy); else if (!root.cursorActive) root.cursorActive = true }
      onActivateRequested: if (root.cursorActive) root.activate(root.cursorKey)
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }
      onDeleteRequested: root.declineCursorAsk()
      onTextKey: function(t) {
        var k = t.toLowerCase()
        if (k === "t") client.toggleReceive()
        else if (k === "p") client.toggleAirplay()
        else if (k === "r") root.scan()
        else if (k === "s") root.pickFiles(null)
        else if (k === "a" && client.asks.length > 0) client.answer(client.asks[0].id, true)
      }

      Flickable {
        id: flick
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        Column {
          id: column
          width: flick.width
          spacing: Style.space(12)

          // ---------- hero: mark, title, state
          PanelHero {
            id: hero
            width: parent.width
            title: lang.t("title")
            meta: root.statusText
            foreground: root.fg
            fontFamily: root.fontFamily
            iconOpacity: root.view.view === "off" || root.unavailable ? 0.6 : 1.0
            iconComponent: Component {
              AirDropIcon {
                iconSize: Style.font.display
                look: root.view.view
                badge: root.view.attention
                color: root.view.view === "receiving" ? Commons.Color.accent : root.fg
                badgeColor: root.urgent
                badgeRing: Commons.Color.popups.background
              }
            }
          }

          Text {
            visible: root.unavailable
            width: parent.width
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            text: lang.t("unavailable.title") + "\n" + (client.backend === "stub" ? lang.t("unavailable.stub") : lang.t("unavailable.help"))
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          Text {
            visible: root.actionNote !== "" || client.actionError !== "" || client.snap.error !== ""
            width: parent.width
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            text: client.actionError !== "" ? client.actionError : (root.actionNote !== "" ? root.actionNote : client.snap.error)
            color: client.actionError !== "" || (root.actionNote === "" && client.snap.error !== "") ? root.urgent : root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }

          PanelSeparator { foreground: root.fg }

          // ---------- receive
          Column {
            width: parent.width
            spacing: Style.space(8)

            PanelSectionHeader {
              text: lang.t("section.receive")
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            Toggle {
              id: receiveRow
              width: parent.width
              label: lang.tn("receive.title", root.receiveMinutes).arg(Commons.I18n.formatNumber(root.receiveMinutes))
              description: client.receiving
                ? lang.t("receive.hintOn").arg(client.deviceName)
                : lang.t("receive.hintOff").arg(client.deviceName)
              checked: client.receiving
              foreground: root.fg
              fontFamily: root.fontFamily
              hasCursor: root.cursorActive && root.cursorKey === "toggle"
              onClicked: client.toggleReceive()
              onHovered: function(on) { if (on) root.setCursor("toggle") }
              onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(receiveRow)
            }

            // The time left, and a way to start the full time again.
            Item {
              visible: client.receiving && client.secondsLeft > 0
              width: parent.width
              implicitHeight: restartRow.implicitHeight

              Rectangle {
                id: remaining
                anchors.left: parent.left
                anchors.right: restartRow.left
                anchors.rightMargin: Style.space(10)
                anchors.verticalCenter: parent.verticalCenter
                height: Math.max(Style.space(4), Math.round(Style.spacing.controlHeight * 0.14))
                radius: height / 2
                color: Qt.alpha(root.fg, 0.15)

                Rectangle {
                  width: Math.max(parent.height, parent.width * Math.min(1, client.secondsLeft / (root.receiveMinutes * 60)))
                  height: parent.height
                  radius: height / 2
                  color: Commons.Color.accent
                  Behavior on width { NumberAnimation { duration: Style.duration(900); easing.type: Easing.Linear } }
                }
              }

              Button {
                id: restartRow
                anchors.right: parent.right
                // Whole pixels, so the border is not split across two.
                width: Math.ceil(implicitWidth)
                text: lang.t("receive.restart")
                iconText: Model.glyph("refresh")
                tooltipText: lang.t("receive.restartTip")
                fontSize: Style.font.bodySmall
                iconSize: Style.font.bodySmall
                foreground: root.fg
                fontFamily: root.fontFamily
                bordered: true
                hasCursor: root.cursorActive && root.cursorKey === "restart"
                onClicked: client.setReceive(true)
                onHovered: function(on) { if (on) root.setCursor("restart") }
              }
            }
          }

          // ---------- AirPlay receiver
          Column {
            visible: root.air.supported
            width: parent.width
            spacing: Style.space(8)

            PanelSeparator { foreground: root.fg }

            PanelSectionHeader {
              text: lang.t("section.airplay")
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            Toggle {
              id: airplayRow
              width: parent.width
              label: lang.t("airplay.title")
              description: root.airplayText
              checked: client.airplayOn
              foreground: root.fg
              fontFamily: root.fontFamily
              hasCursor: root.cursorActive && root.cursorKey === "airplay"
              onClicked: client.toggleAirplay()
              onHovered: function(on) { if (on) root.setCursor("airplay") }
              onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(airplayRow)
            }

            // The code the sender has to type, while one is waiting.
            Rectangle {
              visible: root.air.pin !== ""
              width: parent.width
              implicitHeight: codeColumn.implicitHeight + Style.spacing.rowPaddingX * 2
              radius: Style.cornerRadius
              color: Qt.alpha(Commons.Color.accent, 0.14)
              border.width: 1
              border.color: Qt.alpha(Commons.Color.accent, 0.7)

              Column {
                id: codeColumn
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: Style.space(10)
                anchors.rightMargin: Style.space(10)
                spacing: Style.space(2)

                Text {
                  width: parent.width
                  horizontalAlignment: Text.AlignHCenter
                  textFormat: Text.PlainText
                  text: lang.t("airplay.code").arg(root.air.pin)
                  color: Commons.Color.accent
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.display
                  font.bold: true
                }

                Text {
                  width: parent.width
                  horizontalAlignment: Text.AlignHCenter
                  wrapMode: Text.WordWrap
                  textFormat: Text.PlainText
                  text: root.air.client !== "" ? lang.t("airplay.codeFor").arg(root.air.client) : lang.t("airplay.codeHint")
                  color: root.dim
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                }
              }
            }

            Text {
              visible: root.air.error !== ""
              width: parent.width
              textFormat: Text.PlainText
              wrapMode: Text.WordWrap
              text: root.air.error
              color: root.urgent
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }

            // The mirror opens on its own workspace without taking you there.
            Item {
              visible: root.air.view === "streaming"
              width: parent.width
              implicitHeight: showRow.implicitHeight

              Text {
                anchors.left: parent.left
                anchors.right: showRow.left
                anchors.rightMargin: Style.space(10)
                anchors.verticalCenter: parent.verticalCenter
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                text: lang.t("airplay.showHint")
                color: root.dim
                font.family: root.fontFamily
                font.pixelSize: Style.font.caption
              }

              Button {
                id: showRow
                anchors.right: parent.right
                width: Math.ceil(implicitWidth)
                text: lang.t("airplay.show")
                iconText: Model.glyph("monitor")
                tooltipText: lang.t("airplay.showTip")
                fontSize: Style.font.bodySmall
                iconSize: Style.font.bodySmall
                foreground: root.fg
                fontFamily: root.fontFamily
                bordered: true
                hasCursor: root.cursorActive && root.cursorKey === "airshow"
                onClicked: root.activate("airshow")
                onHovered: function(on) { if (on) root.setCursor("airshow") }
              }
            }
          }

          // ---------- someone wants to send
          Column {
            visible: client.asks.length > 0
            width: parent.width
            spacing: Style.space(8)

            PanelSeparator { foreground: root.fg }

            PanelSectionHeader {
              text: lang.t("section.asks")
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            Repeater {
              model: client.asks
              AskRow {
                required property var modelData
                width: parent ? parent.width : 0
                ask: modelData
              }
            }
          }

          // ---------- nearby devices
          Column {
            visible: !root.unavailable
            width: parent.width
            spacing: Style.space(8)

            PanelSeparator { foreground: root.fg }

            Item {
              width: parent.width
              implicitHeight: Math.max(nearbyTitle.implicitHeight, scanButton.implicitHeight)

              PanelSectionHeader {
                id: nearbyTitle
                anchors.left: parent.left
                anchors.right: scanButton.left
                anchors.rightMargin: Style.space(8)
                anchors.verticalCenter: parent.verticalCenter
                elide: Text.ElideRight
                text: root.choosing
                  ? lang.t("nearby.sendTo").arg(root.filesText(root.pendingFiles.map(root.baseName), root.pendingFiles.length)).toUpperCase()
                  : lang.t("section.nearby")
                foreground: root.fg
                fontFamily: root.fontFamily
              }

              PanelActionButton {
                id: scanButton
                anchors.right: parent.right
                anchors.verticalCenter: parent.verticalCenter
                iconText: client.scanning ? Model.glyph("clock") : Model.glyph("refresh")
                tooltipText: client.scanning ? lang.t("nearby.scanning") : lang.t("nearby.scan")
                foreground: root.fg
                fontFamily: root.fontFamily
                enabled: !client.scanning && !client.sending
                hasCursor: root.cursorActive && root.cursorKey === "scan"
                onHovered: function(on) { if (on) root.setCursor("scan") }
                onClicked: root.scan()
              }
            }

            Text {
              visible: client.devices.length === 0
              width: parent.width
              textFormat: Text.PlainText
              wrapMode: Text.WordWrap
              text: client.scanning ? lang.t("nearby.scanning")
                : (client.scanError !== "" ? client.scanError
                  : (client.devicesAt > 0 ? lang.t("nearby.empty") : lang.t("nearby.never")))
              color: client.scanError !== "" ? root.urgent : root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }

            Repeater {
              model: client.devices
              DeviceRow {
                required property var modelData
                width: parent ? parent.width : 0
                device: modelData
              }
            }

            ActionRow {
              width: parent.width
              rowKey: root.choosing ? "cancel" : "send"
              glyph: root.choosing ? Model.glyph("close") : Model.glyph("send")
              title: root.choosing ? lang.t("nearby.cancel") : lang.t("send.file")
              subtitle: root.choosing ? "" : lang.t("send.fileHint")
              enabled: !client.sending
              onTriggered: root.activate(rowKey)
            }
          }

          // ---------- recent transfers
          Column {
            visible: !root.unavailable
            width: parent.width
            spacing: Style.space(8)

            PanelSeparator { foreground: root.fg }

            PanelSectionHeader {
              text: lang.t("section.recent")
              foreground: root.fg
              fontFamily: root.fontFamily
            }

            Text {
              visible: client.transfers.length === 0
              width: parent.width
              textFormat: Text.PlainText
              text: lang.t("recent.empty")
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
            }

            Repeater {
              model: client.transfers.slice(0, 6)
              TransferRow {
                required property var modelData
                width: parent ? parent.width : 0
                transfer: modelData
              }
            }
          }
        }
      }
    }
  }

  // ---------------------------------------------------------------- rows
  // Someone nearby asks to send: who, what, and the two answers.
  component AskRow: CursorSurface {
    id: askRow
    property var ask: null
    readonly property string rowKey: "ask:" + (ask ? ask.id : "")
    hasCursor: root.cursorActive && root.cursorKey === rowKey
    foreground: root.fg
    implicitHeight: askColumn.implicitHeight + Style.spacing.rowPaddingX * 2
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(askRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      acceptedButtons: Qt.NoButton
      onEntered: root.setCursor(askRow.rowKey)
    }

    Column {
      id: askColumn
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(8)

      Text {
        width: parent.width
        textFormat: Text.PlainText
        wrapMode: Text.WordWrap
        text: lang.t("ask.line")
          .arg(askRow.ask && askRow.ask.sender !== "" ? askRow.ask.sender : lang.t("device.unknown"))
          .arg(root.filesText(askRow.ask ? askRow.ask.files.map(function(f) { return f.name }) : [], askRow.ask ? askRow.ask.fileCount : 0))
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.body
      }

      Text {
        visible: !!askRow.ask && askRow.ask.bytes > 0
        width: parent.width
        textFormat: Text.PlainText
        text: askRow.ask ? Model.formatBytes(askRow.ask.bytes, Commons.I18n.formatNumber) : ""
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Row {
        spacing: Style.space(8)

        Button {
          text: lang.t("ask.accept")
          iconText: Model.glyph("check")
          fontSize: Style.font.bodySmall
          iconSize: Style.font.bodySmall
          foreground: root.fg
          fontFamily: root.fontFamily
          bordered: true
          active: true
          onClicked: client.answer(askRow.ask.id, true)
        }

        Button {
          text: lang.t("ask.decline")
          iconText: Model.glyph("close")
          fontSize: Style.font.bodySmall
          iconSize: Style.font.bodySmall
          foreground: root.fg
          fontFamily: root.fontFamily
          bordered: true
          onClicked: client.answer(askRow.ask.id, false)
        }
      }
    }
  }

  component DeviceRow: CursorSurface {
    id: deviceRow
    property var device: null
    readonly property string rowKey: "device:" + (device ? device.id : "")
    readonly property bool sendingThis: client.sending && !!client.sendDevice && !!device && client.sendDevice.id === device.id
    hasCursor: root.cursorActive && root.cursorKey === rowKey
    current: sendingThis
    foreground: root.fg
    implicitHeight: deviceContent.implicitHeight + Style.spacing.rowPaddingX
    opacity: client.sending && !sendingThis ? 0.5 : 1.0
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(deviceRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: client.sending ? Qt.ArrowCursor : Qt.PointingHandCursor
      onEntered: root.setCursor(deviceRow.rowKey)
      onClicked: root.sendTo(deviceRow.device)
    }

    Item {
      id: deviceContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      implicitHeight: Math.max(deviceGlyph.implicitHeight, deviceText.implicitHeight)

      Item {
        id: deviceGlyph
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Math.round(Style.font.heading * 1.6)
        height: glyphText.implicitHeight
        implicitHeight: height

        Text {
          id: glyphText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: Model.deviceGlyph(deviceRow.device)
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.heading
        }
      }

      Column {
        id: deviceText
        anchors.left: deviceGlyph.right
        anchors.leftMargin: Style.space(10)
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(1)

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: deviceRow.device ? deviceRow.device.name : ""
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: deviceRow.sendingThis ? root.statusText : root.deviceKindText(deviceRow.device)
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }
  }

  component ActionRow: CursorSurface {
    id: actionRow
    property string rowKey: ""
    property string glyph: ""
    property string title: ""
    property string subtitle: ""
    signal triggered()
    hasCursor: root.cursorActive && root.cursorKey === rowKey
    foreground: root.fg
    bordered: true
    implicitHeight: actionContent.implicitHeight + Style.spacing.rowPaddingX
    opacity: enabled ? 1.0 : 0.5
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(actionRow)

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      enabled: actionRow.enabled
      cursorShape: Qt.PointingHandCursor
      onEntered: root.setCursor(actionRow.rowKey)
      onClicked: actionRow.triggered()
    }

    Row {
      id: actionContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      spacing: Style.space(10)

      Text {
        anchors.verticalCenter: parent.verticalCenter
        textFormat: Text.PlainText
        text: actionRow.glyph
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.heading
      }

      Column {
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(1)

        Text {
          textFormat: Text.PlainText
          text: actionRow.title
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
        }

        Text {
          visible: actionRow.subtitle !== ""
          textFormat: Text.PlainText
          text: actionRow.subtitle
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
        }
      }
    }
  }

  component TransferRow: CursorSurface {
    id: transferRow
    property var transfer: null
    readonly property string rowKey: "recent:" + (transfer ? transfer.id : "")
    readonly property string reveal: Model.revealPath(transfer)
    readonly property bool incoming: transfer && transfer.direction === "in"
    readonly property bool failed: transfer && (transfer.state === "failed" || transfer.state === "declined")
    hasCursor: root.cursorActive && root.cursorKey === rowKey
    foreground: root.fg
    implicitHeight: transferContent.implicitHeight + Style.spacing.rowPaddingX
    onHasCursorChanged: if (hasCursor) root.scrollItemIntoView(transferRow)

    readonly property string meta: {
      if (!transfer) return ""
      var parts = [incoming ? lang.t("recent.from").arg(transfer.peer !== "" ? transfer.peer : lang.t("device.unknown"))
                            : lang.t("recent.to").arg(transfer.peer !== "" ? transfer.peer : lang.t("device.unknown"))]
      var state = lang.t("recent.state." + transfer.state, "")
      if (transfer.state !== "done" && state !== "") parts.push(state)
      if (transfer.state === "failed" && transfer.error !== "") parts.push(transfer.error)
      if (transfer.bytes > 0) parts.push(Model.formatBytes(transfer.bytes, Commons.I18n.formatNumber))
      return parts.join(" · ")
    }

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: transferRow.reveal !== "" ? Qt.PointingHandCursor : Qt.ArrowCursor
      onEntered: if (transferRow.reveal !== "") root.setCursor(transferRow.rowKey)
      onClicked: if (transferRow.reveal !== "") client.showInFolder(transferRow.reveal)
    }

    Item {
      id: transferContent
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.leftMargin: Style.space(10)
      anchors.rightMargin: Style.space(10)
      implicitHeight: Math.max(directionGlyph.implicitHeight, transferText.implicitHeight, folderButton.implicitHeight)

      Item {
        id: directionGlyph
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        width: Math.round(Style.font.heading * 1.6)
        height: directionText.implicitHeight
        implicitHeight: height

        Text {
          id: directionText
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: transferRow.failed ? Model.glyph("warning") : (transferRow.incoming ? Model.glyph("download") : Model.glyph("upload"))
          color: transferRow.failed ? root.urgent : root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.heading
        }
      }

      Column {
        id: transferText
        anchors.left: directionGlyph.right
        anchors.leftMargin: Style.space(10)
        anchors.right: folderButton.visible ? folderButton.left : parent.right
        anchors.rightMargin: folderButton.visible ? Style.space(8) : 0
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(1)

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: transferRow.transfer ? root.filesText(transferRow.transfer.files, transferRow.transfer.fileCount) : ""
          color: root.fg
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          elide: Text.ElideMiddle
        }

        Text {
          width: parent.width
          textFormat: Text.PlainText
          text: transferRow.meta
          color: transferRow.failed ? root.urgent : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }

      PanelActionButton {
        id: folderButton
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        visible: transferRow.reveal !== ""
        iconText: Model.glyph("folderOpen")
        tooltipText: lang.t("recent.showInFolder")
        foreground: root.fg
        fontFamily: root.fontFamily
        hasCursor: transferRow.hasCursor
        onClicked: client.showInFolder(transferRow.reveal)
      }
    }
  }
}
