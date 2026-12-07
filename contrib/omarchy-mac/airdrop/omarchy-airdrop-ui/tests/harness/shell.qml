import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A bar with just the AirDrop widget, for looking at it (and taking screenshots) in a headless compositor without
// touching the live desktop. run.sh makes this folder look like the Omarchy shell (qs.Commons, qs.Ui) and starts it.
//   AIRDROP_PLUGIN_DIR  the plugin folder (default ~/.config/omarchy/plugins/rolo.airdrop)
//   AIRDROP_BACKEND     the plugin's backend setting (default stub)
ShellRoot {
  id: shell

  readonly property string pluginDir: Quickshell.env("AIRDROP_PLUGIN_DIR") || (Quickshell.env("HOME") + "/.config/omarchy/plugins/rolo.airdrop")
  readonly property string backend: Quickshell.env("AIRDROP_BACKEND") || "stub"

  // The parts of the real bar's contract that widgets and panels use.
  QtObject {
    id: mockBar
    property color foreground: Commons.Color.bar.text
    property color barForeground: Commons.Color.bar.text
    property color background: Commons.Color.bar.background
    property color urgent: Commons.Color.bar.active
    property string fontFamily: Style.font.family
    property string position: "top"
    property bool vertical: false
    property int barSize: Style.bar.sizeHorizontal
    property bool foregroundAnimationEnabled: true
    property var activePopout: null
    property var clickTargets: []
    property var cards: ({})
    function barSizeFor(name) { return barSize }
    function showTooltip(target, text) {}
    function hideTooltip(target) {}
    function requestPopout(owner) { activePopout = owner }
    function releasePopout(owner) { if (activePopout === owner) activePopout = null }
    function notePopoutCard(card) {}
    function popoutCardFor(key) { return null }
    function targetBelongsToWindow(target, window) { return true }
    function switchPanelFrom(owner, direction) { return false }
    function moduleWidgets(name) { return [] }
    function run(command) {}
  }

  PanelWindow {
    id: barWindow
    anchors { top: true; left: true; right: true }
    implicitHeight: Style.bar.sizeHorizontal
    color: Commons.Color.bar.background

    Row {
      anchors.right: parent.right
      anchors.rightMargin: Style.space(14)
      height: parent.height
      spacing: Style.space(12)

      Repeater {
        model: [String.fromCodePoint(0xF00AF), String.fromCodePoint(0xF05A9), String.fromCodePoint(0xF057E)]  // bluetooth, wifi, volume: neighbours so the spacing reads true
        Text {
          required property string modelData
          anchors.verticalCenter: parent.verticalCenter
          text: modelData
          color: Commons.Color.bar.text
          font.family: Style.font.family
          font.pixelSize: Style.bar.iconFont
          opacity: 0.9
        }
      }

      Loader {
        id: airdrop
        height: parent.height
        width: item ? item.implicitWidth : 0
        Component.onCompleted: setSource("file://" + shell.pluginDir + "/AirDrop.qml", { bar: mockBar, settings: ({ backend: shell.backend }) })
      }

      Text {
        anchors.verticalCenter: parent.verticalCenter
        text: "2:41 PM"
        color: Commons.Color.bar.text
        font.family: Style.font.family
        font.pixelSize: Style.font.body
      }
    }
  }
}
