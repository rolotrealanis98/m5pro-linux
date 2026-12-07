import QtQuick
import QtQuick.Shapes
import qs.Commons
import qs.Commons as Commons

// The AirDrop mark, drawn natively so it takes the theme's colours and stays sharp at any bar size: a dot inside two
// rings that are open at the bottom. While something moves, a wave runs through the three parts: outward when
// sending, inward when receiving, and slower while scanning. A small triangle in the bottom corner (the AirPlay mark)
// says the AirPlay receiver is on; it breathes while a device is mirroring.
Item {
  id: root

  property real iconSize: Style.font.icon
  property color color: Commons.Color.foreground
  // off | unavailable | receiving | sending | incoming | scanning
  property string look: "off"
  // "" | ask | error
  property string badge: ""
  // "" | on | streaming
  property string airplay: ""
  property color badgeColor: Commons.Color.urgent
  property color badgeRing: Commons.Color.background

  width: iconSize
  height: iconSize
  implicitWidth: iconSize
  implicitHeight: iconSize

  readonly property bool animated: (look === "sending" || look === "incoming" || look === "scanning") && !Style.reduceMotion
  readonly property bool crossed: look === "unavailable"
  readonly property real stroke: Math.max(1.3, iconSize * 0.1)
  readonly property real outer: iconSize / 2 - stroke / 2
  readonly property real inner: outer * 0.56
  readonly property real dot: Math.max(stroke * 0.75, iconSize * 0.085)

  // A 0..1 clock, only while a wave is wanted. Constant motion, so it is the one place a linear curve is right.
  property real clock: 0
  NumberAnimation on clock {
    from: 0
    to: 1
    duration: root.look === "scanning" ? 1600 : 1100
    loops: Animation.Infinite
    running: root.animated
  }

  // How lit a part is: a bright pulse at its offset on the clock, a dim floor elsewhere.
  function lit(offset) {
    if (!animated) return 1
    var d = Math.abs(clock - offset)
    d = Math.min(d, 1 - d)
    return 0.28 + 0.72 * Math.max(0, 1 - d / 0.3)
  }

  readonly property bool inward: look === "incoming"
  readonly property real dotLit: lit(inward ? 0.66 : 0)
  readonly property real innerLit: lit(0.33)
  readonly property real outerLit: lit(inward ? 0 : 0.66)

  Shape {
    anchors.fill: parent
    antialiasing: true
    // Smooth edges without a multisampled layer, which the software renderer does not draw.
    preferredRendererType: Shape.CurveRenderer

    ShapePath {
      strokeWidth: 0
      fillColor: Qt.alpha(root.color, root.dotLit)
      PathAngleArc {
        centerX: root.width / 2
        centerY: root.height / 2
        radiusX: root.dot
        radiusY: root.dot
        startAngle: 0
        sweepAngle: 360
      }
    }

    ShapePath {
      strokeWidth: root.stroke
      strokeColor: Qt.alpha(root.color, root.innerLit)
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      PathAngleArc {
        centerX: root.width / 2
        centerY: root.height / 2
        radiusX: root.inner
        radiusY: root.inner
        startAngle: 132
        sweepAngle: 276
      }
    }

    ShapePath {
      strokeWidth: root.stroke
      strokeColor: Qt.alpha(root.color, root.outerLit)
      fillColor: "transparent"
      capStyle: ShapePath.RoundCap
      PathAngleArc {
        centerX: root.width / 2
        centerY: root.height / 2
        radiusX: root.outer
        radiusY: root.outer
        startAngle: 132
        sweepAngle: 276
      }
    }
  }

  Rectangle {
    visible: root.crossed
    anchors.centerIn: parent
    width: parent.width * 1.2
    height: Math.max(1.5, parent.height * 0.12)
    radius: height / 2
    color: root.color
    rotation: -45
  }

  Shape {
    id: airplayMark
    visible: root.airplay !== ""
    anchors.right: parent.right
    anchors.bottom: parent.bottom
    anchors.rightMargin: -root.iconSize * 0.06
    anchors.bottomMargin: -root.iconSize * 0.06
    width: Math.max(6, root.iconSize * 0.54)
    height: Math.max(5, root.iconSize * 0.44)
    antialiasing: true
    preferredRendererType: Shape.CurveRenderer
    opacity: 1

    SequentialAnimation on opacity {
      running: root.airplay === "streaming" && !Style.reduceMotion && airplayMark.visible
      loops: Animation.Infinite
      onRunningChanged: if (!running) airplayMark.opacity = 1
      NumberAnimation { to: 0.45; duration: 900; easing.type: Easing.InOutSine }
      NumberAnimation { to: 1; duration: 900; easing.type: Easing.InOutSine }
    }

    ShapePath {
      strokeWidth: 1
      strokeColor: root.badgeRing
      fillColor: Commons.Color.accent
      joinStyle: ShapePath.RoundJoin
      startX: airplayMark.width / 2
      startY: 0.5
      PathLine { x: airplayMark.width - 0.5; y: airplayMark.height - 0.5 }
      PathLine { x: 0.5; y: airplayMark.height - 0.5 }
      PathLine { x: airplayMark.width / 2; y: 0.5 }
    }
  }

  Rectangle {
    visible: root.badge !== ""
    width: Math.max(6, root.iconSize * (root.badge === "error" ? 0.46 : 0.38))
    height: width
    radius: width / 2
    color: root.badgeColor
    border.color: root.badgeRing
    border.width: 1
    anchors.right: parent.right
    anchors.top: parent.top

    Text {
      visible: root.badge === "error"
      anchors.centerIn: parent
      textFormat: Text.PlainText
      text: "!"
      color: root.badgeRing
      font.family: Style.font.family
      font.pixelSize: Math.max(6, parent.height * 0.76)
      font.bold: true
    }
  }
}
