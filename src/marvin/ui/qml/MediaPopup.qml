import QtQuick
import QtQuick.Controls.Basic
import "."

// A Popup is reparented to the window overlay. Work in its logical pixels,
// including on a zoomed page inside a scrolled and scaled application shell.
Popup {
    id: pop
    required property Item trigger
    required property color accent
    property bool centered: false
    property real preferredWidth: 350
    property real preferredHeight: 240
    property real gutter: 10
    parent: trigger.Overlay.overlay
    popupType: Popup.Item
    modal: centered
    focus: true
    margins: gutter
    padding: centered ? 20 : 6
    readonly property real areaWidth: Math.max(1,(parent?.width||1)-2*gutter)
    readonly property real areaHeight: Math.max(1,(parent?.height||1)-2*gutter)
    readonly property rect target: {
        if(!visible || !parent) return Qt.rect(0,0,0,0)
        // Re-evaluate the mapping on resize, rail changes, zoom and scroll.
        let win=trigger.Window.window
        let scroll=win?.briefingScroll
        let geometry=[areaWidth,areaHeight,win?.zoom,scroll?.width,scroll?.height,
                      scroll?.contentY,trigger.x,trigger.y]
        return trigger.mapToItem(parent,0,0,trigger.width,trigger.height)
    }
    readonly property real above: target.y-gutter-5
    readonly property real below: areaHeight+gutter-(target.y+target.height)-5
    readonly property real room: Math.max(above,below)
    width: Math.min(preferredWidth,areaWidth)
    height: Math.min(preferredHeight,areaHeight,centered || room<100 ? areaHeight : room)
    x: gutter+Math.max(0,Math.min(areaWidth-width,centered?(areaWidth-width)/2:(target.x+target.width)-width-gutter))
    y: gutter+Math.max(0,Math.min(areaHeight-height,centered?(areaHeight-height)/2:
        below>=height || below>=above ? (target.y+target.height)+5-gutter : above-height))
    background: Rectangle {
        objectName:pop.objectName+"Frame"
        radius:pop.centered?22:14
        color:Theme.surface
        border.color:pop.accent
    }
}
