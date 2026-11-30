# Display orientation and arrangement (2026-11-30)

Tracker: https://github.com/rolotrealanis98/m4-m5-linux/issues/57
Kernel: 7.3.0-gdb1ac6b01504

## What broke

The customized Display panel had no orientation or placement controls, and its view of the desk omitted the paired computer.

## Cause

The panel exposed only the focused output's existing controls. On a multi-monitor setup the backend also used automatic placement when changing a monitor rule. The KM Link daemon already exports a live peer and configured crossing geometry through its runtime status file.

## Fix

Added a scale-aware arrangement map, local display selection, quarter-turn orientation, drag placement, and centered placement above, below, left, or right of another local output. The existing timed confirmation saves accepted settings to the existing overrides file. The backend preserves the current coordinates when rebuilding a rule and restores saved geometry after reload or hotplug. A fresh connected KM Link peer appears at the configured crossing as a reference. The map uses physical size and seam offset when available, and shows connection status alone when the daemon lacks usable placement data.

## Files changed

The five files below are under the user plugin directory `~/.config/omarchy/plugins/rolo.display/`. No packages were installed.

```diff
--- a/Display.qml
+++ b/Display.qml
@@ -95,6 +95,34 @@
     { value: "on", label: strings.t("hdr.on") }
   ]
 
+  property bool xDraggingDisplay: false
+  property string xDisplayName: ""
+  property string xAnchorName: ""
+  readonly property var xLocalDisplays: xs.monitors.filter(function(m) { return m.enabled })
+  readonly property var xDisplay: xLocalDisplays.find(function(m) { return m.name === xDisplayName }) || xMon
+  readonly property var xOtherDisplays: xLocalDisplays.filter(function(m) { return xDisplay && m.name !== xDisplay.name })
+  readonly property var xAnchor: xOtherDisplays.find(function(m) { return m.name === xAnchorName }) || xOtherDisplays[0]
+  // Bind the map to geometry only so an unchanged status poll does not rebuild its delegates.
+  readonly property string xArrangementData: JSON.stringify(X.arrangement(xLocalDisplays, xs.kmlink))
+  readonly property var xArrangement: JSON.parse(xArrangementData)
+  readonly property var xDirections: ["left", "right", "above", "below"]
+  readonly property var xDirectionOptions: xDirections.map(function(edge) {
+    return { value: edge, label: strings.t("arrange." + edge) }
+  })
+
+  function xGeometry(cmd, value, previous, name) {
+    if (xConfirm || value === previous) return
+    var args = [cmd, value, name]
+    xRun(args.concat("--try"))
+    xAsk("geometry", args, [cmd, previous, name, "--try"])
+  }
+
+  function xPlace(display, x, y) {
+    if (!display) return
+    xGeometry("place", Math.round(x) + "x" + Math.round(y),
+      display.x + "x" + display.y, display.name)
+  }
+
   function xVal(key, real) {
     var v = xOpt[key]
     return v === undefined ? real : v
@@ -352,7 +380,7 @@
 
   Timer { id: xReapplySoon; interval: 400; onTriggered: if (!xReapplyProc.running) xReapplyProc.running = true }
 
-  Timer { interval: 5000; running: root.opened; repeat: true; triggeredOnStart: true; onTriggered: root.xRefresh() }
+  Timer { interval: 5000; running: root.opened; repeat: true; triggeredOnStart: true; onTriggered: if (!root.xDraggingDisplay) root.xRefresh() }
 
   Timer { interval: 8000; running: root.xError !== ""; onTriggered: root.xError = "" }
 
@@ -623,6 +651,155 @@
       spacing: parent && parent.spacing !== undefined ? parent.spacing : Style.space(14)
 
       PanelSeparator {
+        visible: arrangementBox.visible
+        foreground: root.bar.foreground
+      }
+
+      Column {
+        id: arrangementBox
+        visible: !!root.xDisplay
+        width: parent.width
+        spacing: Style.space(10)
+
+        XHeader { text: strings.t("arrange.title") }
+
+        Item {
+          id: map
+          width: parent.width
+          height: Style.space(128)
+          clip: true
+
+          readonly property var bounds: X.arrangementBounds(root.xArrangement)
+          readonly property real zoom: Math.max(0, Math.min(
+            (width - Style.space(8)) / bounds.width, (height - Style.space(8)) / bounds.height))
+
+          Repeater {
+            model: root.xArrangement
+
+            Rectangle {
+              id: tile
+              required property var modelData
+              readonly property bool selected: !modelData.peer && root.xDisplay?.name === modelData.name
+              property real dx: 0
+              property real dy: 0
+              property real dragZoom: 1
+              x: (map.width - map.bounds.width * map.zoom) / 2
+                + (modelData.x - map.bounds.x) * map.zoom + dx
+              y: (map.height - map.bounds.height * map.zoom) / 2
+                + (modelData.y - map.bounds.y) * map.zoom + dy
+              width: Math.max(1, modelData.width * map.zoom - 2)
+              height: Math.max(1, modelData.height * map.zoom - 2)
+              z: drag.active ? 2 : selected ? 1 : 0
+              radius: Style.cornerRadius
+              color: modelData.peer ? Qt.rgba(root.bar.foreground.r, root.bar.foreground.g, root.bar.foreground.b, 0.08)
+                : Style.controlFill(false, selected, root.bar.foreground, Commons.Color.accent)
+              border.color: selected ? Commons.Color.accent : root.bar.foreground
+              border.width: selected ? 2 : 1
+
+              Text {
+                anchors.fill: parent
+                anchors.margins: Style.space(4)
+                text: tile.modelData.name
+                textFormat: Text.PlainText
+                color: root.bar.foreground
+                font.family: root.bar.fontFamily
+                font.pixelSize: Style.font.caption
+                elide: Text.ElideRight
+                horizontalAlignment: Text.AlignHCenter
+                verticalAlignment: Text.AlignVCenter
+                visible: height >= implicitHeight
+              }
+
+              TapHandler {
+                enabled: !tile.modelData.peer && !root.xConfirm
+                onTapped: root.xDisplayName = tile.modelData.name
+              }
+
+              DragHandler {
+                id: drag
+                enabled: !tile.modelData.peer && root.xLocalDisplays.length > 1 && !root.xConfirm
+                target: null
+                onActiveTranslationChanged: {
+                  if (!active) return
+                  tile.dx = activeTranslation.x
+                  tile.dy = activeTranslation.y
+                }
+                onActiveChanged: {
+                  if (active) {
+                    root.xDraggingDisplay = true
+                    tile.dragZoom = map.zoom
+                    return
+                  }
+                  root.xDraggingDisplay = false
+                  const display = root.xLocalDisplays.find(function(m) { return m.name === tile.modelData.name })
+                  root.xDisplayName = tile.modelData.name
+                  if (display && tile.dragZoom > 0 && (tile.dx !== 0 || tile.dy !== 0))
+                    root.xPlace(display, display.x + tile.dx / tile.dragZoom, display.y + tile.dy / tile.dragZoom)
+                  tile.dx = 0
+                  tile.dy = 0
+                }
+              }
+            }
+          }
+        }
+
+        XCaption {
+          visible: !!root.xs.kmlink
+          text: root.xs.kmlink ? strings.t(root.xArrangement.some(function(r) { return r.peer })
+            ? "arrange.linkMap" : "arrange.linkActive").arg(root.xs.kmlink.peer || "KM Link") : ""
+        }
+
+        XPills {
+          visible: root.xLocalDisplays.length > 1
+          enabled: !root.xConfirm
+          maxColumns: 3
+          options: root.xLocalDisplays.map(function(m) { return { value: m.name, label: m.name } })
+          value: root.xDisplay ? root.xDisplay.name : ""
+          onPicked: function(v) { root.xDisplayName = v }
+        }
+
+        XHeader { text: strings.t("arrange.rotation") }
+
+        XPills {
+          enabled: !root.xConfirm
+          options: ["0°", "90°", "180°", "270°"].map(function(label, i) {
+            return { value: String(i), label: label }
+          })
+          value: root.xDisplay ? String(root.xDisplay.transform) : ""
+          onPicked: function(v) {
+            const display = root.xDisplay
+            if (display) root.xGeometry("rotate", v, String(display.transform), display.name)
+          }
+        }
+
+        XCaption {
+          visible: !!root.xAnchor
+          text: root.xAnchor ? strings.t("arrange.relative").arg(root.xAnchor.name) : ""
+        }
+
+        XPills {
+          visible: root.xOtherDisplays.length > 1
+          enabled: !root.xConfirm
+          maxColumns: 3
+          options: root.xOtherDisplays.map(function(m) { return { value: m.name, label: m.name } })
+          value: root.xAnchor ? root.xAnchor.name : ""
+          onPicked: function(v) { root.xAnchorName = v }
+        }
+
+        XPills {
+          visible: !!root.xAnchor
+          enabled: !root.xConfirm
+          options: root.xDirectionOptions
+          onPicked: function(edge) {
+            const p = X.adjacent(X.displayRect(root.xDisplay), X.displayRect(root.xAnchor), edge)
+            root.xPlace(root.xDisplay, p.x, p.y)
+          }
+        }
+
+        XConfirmRow { what: "geometry" }
+      }
+
+      PanelSeparator {
         visible: modeBox.visible
         foreground: root.bar.foreground
       }
@@ -730,6 +907,7 @@
 
       Button {
         visible: root.xs.overrides
+        enabled: !root.xConfirm
         width: parent.width
         text: strings.t("reset.button")
         fontSize: Style.font.bodySmall
--- a/DisplayModel.js
+++ b/DisplayModel.js
@@ -16,6 +16,7 @@
 function emptyState() {
   return {
     monitors: [],
+    kmlink: null,
     vrr: -1,
     autoHdr: -1,
     scaleChecksOff: false,
@@ -51,6 +52,9 @@
       focused: m.focused === true,
       enabled: m.enabled !== false,
       builtin: m.builtin === true,
+      x: Math.round(num(m.x, 0)),
+      y: Math.round(num(m.y, 0)),
+      transform: Math.max(0, Math.min(7, Math.round(num(m.transform, 0)))),
       width: w,
       height: h,
       refresh: num(m.refresh, 0),
@@ -90,6 +94,8 @@
   if (d.autoBrightness && d.autoBrightness.supported === true) s.autoBrightness = { supported: true, on: d.autoBrightness.on === true }
   if (d.nightlight && d.nightlight.supported === true) s.nightlight = { supported: true, on: d.nightlight.on === true }
 
+  s.kmlink = d.kmlink && typeof d.kmlink.peer === "string" ? d.kmlink : null
+
   var o = d.overrides
   s.overrides = !!o && typeof o === "object" && !Array.isArray(o) && Object.keys(o).length > 0
   return s
@@ -107,6 +113,64 @@
   return first
 }
 
+function displayRect(m) {
+  var size = looksLike(scale120(m.scale), m.width, m.height)
+  var turned = m.transform % 2 === 1
+  return { name: m.name, x: m.x, y: m.y, width: turned ? size.height : size.width,
+    height: turned ? size.width : size.height, peer: false }
+}
+
+function adjacent(rect, anchor, edge, offset) {
+  var vertical = edge === "above" || edge === "below"
+  var along = offset || 0
+  return {
+    x: Math.round(vertical ? anchor.x + (anchor.width - rect.width) / 2 + along
+      : edge === "left" ? anchor.x - rect.width : anchor.x + anchor.width),
+    y: Math.round(vertical ? (edge === "above" ? anchor.y - rect.height : anchor.y + anchor.height)
+      : anchor.y + (anchor.height - rect.height) / 2 + along)
+  }
+}
+
+function arrangement(monitors, link) {
+  var rects = monitors.filter(function(m) { return m.enabled }).map(displayRect)
+  if (!link || !link.portal) return rects
+
+  var edge = ({ left: "left", right: "right", top: "above", bottom: "below" })[link.edge]
+  var anchor = rects.find(function(r) { return r.name === link.portal.monitor })
+  if (!anchor || typeof edge !== "string") return rects
+
+  var local = link.portal.localMm
+  var remote = link.portal.remoteMm
+  var offset = 0
+  var width, height
+  if (local && remote && local[0] > 0 && local[1] > 0 && remote[0] > 0 && remote[1] > 0) {
+    width = anchor.width * remote[0] / local[0]
+    height = anchor.height * remote[1] / local[1]
+    var horizontalSeam = edge === "above" || edge === "below"
+    offset = num(link.portal.offsetMm, 0) * (horizontalSeam ? anchor.width / local[0] : anchor.height / local[1])
+  } else {
+    // The status file only identifies the seam's peer display via its physical dimensions.
+    var d = Array.isArray(link.displays) && link.displays.length === 1 ? link.displays[0] : null
+    if (!d || !d.width || !d.height) return rects
+    width = Number(d.width)
+    height = Number(d.height)
+  }
+  if (!isFinite(width) || !isFinite(height) || width <= 0 || height <= 0) return rects
+  var size = { width: width, height: height }
+  var p = adjacent(size, anchor, edge, offset)
+  rects.push({ name: link.peer || "KM Link", peer: true, x: p.x, y: p.y, width: width, height: height })
+  return rects
+}
+
+function arrangementBounds(rects) {
+  if (rects.length === 0) return { x: 0, y: 0, width: 1, height: 1 }
+  var left = Math.min.apply(null, rects.map(function(r) { return r.x }))
+  var top = Math.min.apply(null, rects.map(function(r) { return r.y }))
+  var right = Math.max.apply(null, rects.map(function(r) { return r.x + r.width }))
+  var bottom = Math.max.apply(null, rects.map(function(r) { return r.y + r.height }))
+  return { x: left, y: top, width: right - left, height: bottom - top }
+}
+
 function scaleStops() { return SCALE_STOPS.slice() }
 
 function scale120(scale) { return Math.round(num(scale, 1) * 120) }
@@ -263,6 +327,7 @@
 
 if (typeof module !== "undefined") {
   module.exports = {
+    displayRect: displayRect, adjacent: adjacent, arrangement: arrangement, arrangementBounds: arrangementBounds,
     parseState: parseState, focused: focused, scaleStops: scaleStops, scale120: scale120, isClean: isClean,
     nearestStop: nearestStop, scaleDecimals: scaleDecimals, looksLike: looksLike, parseMode: parseMode,
     rateDecimals: rateDecimals, resolutions: resolutions, rates: rates, currentMode: currentMode, modeFor: modeFor,
--- a/display-ctl
+++ b/display-ctl
@@ -7,6 +7,8 @@
 #   display-ctl state                           everything the panel shows, as JSON
 #   display-ctl scale SCALE [MONITOR]           1 to 4, in steps of 1/120
 #   display-ctl mode WxH@RATEHz|preferred [MONITOR] [--try]
+#   display-ctl rotate 0|1|2|3 MONITOR [--try]
+#   display-ctl place XxY MONITOR [--try]     signed logical coordinates
 #   display-ctl vrr 0|1|2|3                     off, on, fullscreen only, fullscreen video and games
 #   display-ctl hdr off|auto|on [MONITOR] [--try]
 #   display-ctl xdr NITS|off                    the built-in panel's brightness ceiling (m5pro-xdr)
@@ -66,9 +68,9 @@
 
 # One hl.monitor call that carries the whole rule, so the result does not depend on what an earlier rule held.
 # Empty arguments keep what the monitor has now.
-apply_monitor() { # monitor-json [scale-in-1/120] [mode] [cm] [bitdepth]
+apply_monitor() { # monitor-json [scale-in-1/120] [mode] [cm] [bitdepth] [transform] [position]
   local m=$1 k=${2:-} mode=${3:-} cm=${4:-} bits=${5:-}
-  local name w h r x y tr count pos mw mh
+  local name w h r x y tr pos mw mh
   name=$(jq -r '.name' <<<"$m")
   valid_name "$name" || die "unsafe monitor name"
   read -r w h r x y tr < <(jq -r '[.width, .height, .refreshRate, .x, .y, (.transform // 0)] | @tsv' <<<"$m")
@@ -81,10 +83,9 @@
   [[ $cm =~ ^[a-z0-9]+$ ]] || cm=srgb
   [[ -n $bits ]] || bits=$(jq -r 'if ((.currentFormat // "") | test("2101010|16161616")) then 10 else 8 end' <<<"$m")
   [[ $bits == 8 || $bits == 10 ]] || bits=8
-  # Alone, the monitor stays where it is. Beside others Hyprland places it, as Omarchy's own scaling does.
-  count=$(monitors | jq '[.[] | select(.disabled != true)] | length')
-  if ((count > 1)); then pos=auto; else pos="${x}x${y}"; fi
-  [[ $pos =~ ^-?[0-9]+x-?[0-9]+$ ]] || pos=auto
+  tr=${6:-$tr}
+  pos=${7:-${x}x${y}}
+  [[ $tr =~ ^[0-7]$ && $pos =~ ^-?[0-9]{1,5}x-?[0-9]{1,5}$ ]] || die "invalid transform or position"
   mw=$w mh=$h
   if [[ $mode =~ ^([0-9]+)x([0-9]+)@ ]]; then mw=${BASH_REMATCH[1]} mh=${BASH_REMATCH[2]}; fi
   # A scale between the exact ones is rounded to the nearest exact one unless the check is off.
@@ -118,10 +119,21 @@
   esac
 }
 
+kmlink_state() {
+  local file=${XDG_RUNTIME_DIR:-/tmp}/kmlink.json stamp now
+  stamp=$(stat -c %Y -- "$file" 2>/dev/null) || return 0
+  now=$(date +%s)
+  # The daemon replaces this file every two seconds; ignore a stopped daemon's last snapshot.
+  (( now >= stamp && now - stamp < 10 )) || return 0
+  jq -c '
+    select(.state == "connected" or .state == "remote" or .state == "linked" or .state == "driven")
+    | {peer, edge: .settings.edge, portal, displays: .macDisplays}
+  ' "$file" 2>/dev/null
+}
+
 cmd_state() {
-  local mons vrr ahdr chk xdr ab night
-  mons=$(monitors)
-  [[ -n $mons ]] || mons='[]'
+  local mons vrr ahdr chk xdr ab night km
+  mons=$(monitors) || mons='[]'
   vrr=$(opt misc.vrr)
   ahdr=$(opt render.cm_auto_hdr)
   chk=$(opt debug.disable_scale_checks)
@@ -143,18 +155,19 @@
       night='{"supported":true,"on":true}'
     fi
   fi
-  jq -cn --argjson mons "$mons" --arg vrr "$vrr" --arg ahdr "$ahdr" --arg chk "$chk" \
+  km=$(kmlink_state)
+  jq -cn --argjson km "${km:-null}" --argjson mons "$mons" --arg vrr "$vrr" --arg ahdr "$ahdr" --arg chk "$chk" \
     --argjson xdr "$xdr" --argjson ab "$ab" --argjson night "$night" --argjson ov "$(ov)" '
     { monitors: [ $mons[] | {
         name, focused: (.focused == true), enabled: (.disabled != true),
         builtin: (.name | test("^(eDP|LVDS|DSI)-")),
-        width, height, refresh: .refreshRate, scale, transform: (.transform // 0),
+        width, height, x, y, refresh: .refreshRate, scale, transform: (.transform // 0),
         vrr: (.vrr == true), vrrCapable: (.hardwareDetails.vrrCapable // null), hdrCapable: (.hardwareDetails.hdr // null),
         cm: (.colorManagementPreset // ""),
         bitdepth: (if ((.currentFormat // "") | test("2101010|16161616")) then 10 else 8 end),
         modes: ((.availableModes // [])[:200]) } ],
       vrr: ($vrr | tonumber? // null), autoHdr: ($ahdr | tonumber? // null), scaleChecksOff: ($chk == "true"),
-      xdr: $xdr, autoBrightness: $ab, nightlight: $night, overrides: $ov }'
+      xdr: $xdr, autoBrightness: $ab, nightlight: $night, kmlink: $km, overrides: $ov }'
 }
 
 cmd_scale() {
@@ -182,6 +195,19 @@
   if [[ $mode == preferred ]]; then ov_set --arg n "$name" 'del(.monitors[$n].mode)'; else ov_set --arg n "$name" --arg x "$mode" '.monitors[$n].mode = $x'; fi
 }
 
+cmd_geometry() {
+  local field=$1 value=${2:-} name=${3:-} try=${4:-} m tr="" pos=""
+  case $field in
+    transform) [[ $value =~ ^[0-7]$ ]] || die "invalid rotation"; tr=$value ;;
+    position) [[ $value =~ ^-?[0-9]{1,5}x-?[0-9]{1,5}$ ]] || die "invalid position"; pos=$value ;;
+  esac
+  valid_name "$name" || die "specify a monitor"
+  m=$(mon_json "$name") || die "no such monitor"
+  jq -e '.disabled != true' <<<"$m" >/dev/null || die "monitor is disabled"
+  apply_monitor "$m" "" "" "" "" "$tr" "$pos"
+  [[ $try == --try ]] || ov_set --arg n "$name" --arg field "$field" --arg value "$value" '.monitors[$n][$field] = $value'
+}
+
 cmd_vrr() {
   [[ ${1:-} =~ ^[0-3]$ ]] || die "usage: display-ctl vrr 0|1|2|3"
   lua "hl.config({ misc = { vrr = $1 } })"
@@ -238,10 +264,8 @@
 }
 
 cmd_reapply() {
-  local o mons name m k mode hdr need bare want
+  local o mons name m k mode hdr need bare want tr pos
   [[ -s $OV ]] || return 0
-  exec 9>"$LOCK"
-  flock -w 10 9 || return 0
   drop_foreign_scale
   o=$(ov)
   mons=$(monitors) || return 0
@@ -264,7 +288,19 @@
         | .width == ($want.w | tonumber) and .height == ($want.h | tonumber)
           and ((.refreshRate - ($want.r | tonumber)) | fabs) < 0.6' <<<"$m" >/dev/null || need=1
     fi
-    ((need)) && apply_monitor "$m" "$k" "$bare"
+    tr=$(jq -r --arg n "$name" '.monitors[$n].transform // empty' <<<"$o")
+    pos=$(jq -r --arg n "$name" '.monitors[$n].position // empty' <<<"$o")
+    if [[ $tr =~ ^[0-7]$ ]]; then
+      [[ $tr == "$(jq -r '.transform // 0' <<<"$m")" ]] || need=1
+    else
+      tr=""
+    fi
+    if [[ $pos =~ ^-?[0-9]{1,5}x-?[0-9]{1,5}$ ]]; then
+      [[ $pos == "$(jq -r '"\(.x)x\(.y)"' <<<"$m")" ]] || need=1
+    else
+      pos=""
+    fi
+    ((need)) && apply_monitor "$m" "$k" "$bare" "" "" "$tr" "$pos"
     if [[ $hdr == off || $hdr == auto || $hdr == on ]]; then
       m=$(mon_json "$name") && [[ $(hdr_mode "$m") != "$hdr" ]] && apply_hdr "$m" "$hdr"
     fi
@@ -281,10 +317,16 @@
 
 cmd=${1:-}
 [[ $# -gt 0 ]] && shift
+if [[ $cmd != state ]]; then
+  exec 9>"$LOCK" || die "could not open settings lock"
+  flock -w 10 9 || die "display settings are busy"
+fi
 case $cmd in
 state) cmd_state ;;
 scale) cmd_scale "$@" ;;
 mode) cmd_mode "$@" ;;
+rotate) cmd_geometry transform "$@" ;;
+place) cmd_geometry position "$@" ;;
 vrr) cmd_vrr "$@" ;;
 hdr) cmd_hdr "$@" ;;
 xdr) cmd_xdr "$@" ;;
--- a/i18n/en.json
+++ b/i18n/en.json
@@ -32,5 +32,14 @@
   "confirm.keep": "Keep",
   "confirm.revert": "Go back",
   "reset.button": "Reset display settings",
-  "error.text": "Not changed: %1"
+  "error.text": "Not changed: %1",
+  "arrange.title": "ARRANGEMENT",
+  "arrange.rotation": "ORIENTATION",
+  "arrange.linkMap": "%1 is shown at the crossing edge configured in KM Link.",
+  "arrange.linkActive": "KM Link connected to %1. Display placement is unavailable.",
+  "arrange.relative": "Place relative to %1",
+  "arrange.left": "Left",
+  "arrange.right": "Right",
+  "arrange.above": "Above",
+  "arrange.below": "Below"
 }
--- a/tests/test_display_model.js
+++ b/tests/test_display_model.js
@@ -66,4 +66,24 @@
 s = X.parseState('{"xdr":{"supported":true,"max":1300,"sdr":600,"peak":1600,"nits":650,"range":1300}}')
 assert.deepStrictEqual([s.xdr.max, s.xdr.range], [1300, 1300])
 
+// Geometry is in logical pixels after rotation and scale.
+const geometry = X.parseState(JSON.stringify({
+  monitors: [
+    { name: "eDP-2", width: 3456, height: 2234, scale: 2, x: 0, y: 0 },
+    { name: "HDMI-A-1", width: 1920, height: 1080, scale: 1.5, x: -720, y: 0, transform: 1 },
+    { name: "DP-1", width: 1920, height: 1080, enabled: false }
+  ],
+  kmlink: {
+    peer: "Peer", edge: "right",
+    portal: { monitor: "eDP-2", localMm: [300, 200], remoteMm: [600, 400], offsetMm: 20 }
+  }
+}))
+const rects = X.arrangement(geometry.monitors, geometry.kmlink)
+assert.deepStrictEqual(rects[1], { name: "HDMI-A-1", x: -720, y: 0, width: 720, height: 1280, peer: false })
+assert.deepStrictEqual(rects[2], { name: "Peer", x: 1728, y: -447, width: 3456, height: 2234, peer: true })
+assert.deepStrictEqual(X.adjacent(rects[1], rects[0], "above"), { x: 504, y: -1280 })
+assert.deepStrictEqual(X.adjacent(rects[1], rects[0], "left"), { x: -720, y: -81 })
+assert.deepStrictEqual(X.arrangementBounds(rects), { x: -720, y: -447, width: 5904, height: 2234 })
+assert.strictEqual(X.arrangement(geometry.monitors, null).length, 2)
+
 console.log("ok")
```

## Verified

- `bash -n display-ctl`, `node tests/test_display_model.js`, and QML parsing with `qmlformat Display.qml` passed. Standalone lint could not resolve the shell's QML imports.
- A temporary `hyprctl` fixture verified negative coordinates, trial without persistence, saved rotation and placement, combined reapply, invalid-input rejection, and expiration of stale KM Link state.
- A read-only check detected the active pairing in the live KM Link runtime file. This session could not access the Hyprland socket or user bus, so panel rendering and live rotation, placement, timeout, and cursor crossing remain unverified. The active geometry was not changed.
- Direct GitHub access failed to resolve the host in both clones when attempting to pull with rebase.

## Rollback

Restore the plugin files from their backups. If a new orientation or position was already saved, remove just its `transform` and `position` entries from the relevant monitor object in `~/.config/rolo-display/overrides.json` before the next compositor reload.

```bash
cd ~/.config/omarchy/plugins/rolo.display
for f in Display.qml DisplayModel.js display-ctl i18n/en.json tests/test_display_model.js; do
  cp -a "$f.pre-display-arrangement" "$f"
done
```
