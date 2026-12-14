import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Rectangle {
    id: plot
    required property var displays
    required property var activeWindow
    required property var selection
    required property var request
    required property string inventoryState
    property color ink: Theme.moduleStyle("desktop").ink
    readonly property var extent: {
        if (!displays.length)
            return {
                x: 0,
                y: 0,
                w: 1,
                h: 1
            };
        const boxes = displays.map(d => d.bounds);
        const x = Math.min(...boxes.map(b => b.x)), y = Math.min(...boxes.map(b => b.y));
        return {
            x: x,
            y: y,
            w: Math.max(...boxes.map(b => b.x + b.width)) - x,
            h: Math.max(...boxes.map(b => b.y + b.height)) - y
        };
    }
    readonly property bool inspector: width >= 620 && displays.length > 0
    readonly property real marginRight: inspector ? 174 : 0
    readonly property var measured: request?.bounds || selection?.bounds || null
    readonly property real ratio: Math.max(.001, Math.min((width - marginRight - 50) / extent.w, (height - 64) / extent.h))
    readonly property real leftEdge: (width - marginRight - extent.w * ratio) / 2
    readonly property real topEdge: (height - extent.h * ratio) / 2
    implicitHeight: 224
    radius: 8
    clip: true
    color: Qt.tint(Theme.bg, Qt.rgba(ink.r, ink.g, ink.b, .04))
    border.color: Theme.border
    Canvas {
        id: grid
        anchors.fill: parent
        property color gridInk: Theme.border
        onGridInkChanged: requestPaint()
        onPaint: {
            const c = getContext("2d");
            c.reset();
            c.fillStyle = gridInk;
            for (let x = 12; x < width; x += 18)
                for (let y = 12; y < height; y += 18)
                    c.fillRect(x, y, 1.3, 1.3);
        }
    }
    Rectangle {
        visible: plot.inspector
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.margins: 12
        width: plot.marginRight - 12
        radius: 5
        color: Theme.surface
        border.color: Theme.border
        Column {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.margins: 12
            spacing: 5
            Glyph {
                symbol: "crosshair"
                color: plot.ink
                width: 20
                height: 20
            }
            Txt {
                width: parent.width
                text: plot.request?.bounds ? qsTranslate("DesktopMap", "Request target") : plot.selection?.bounds ? qsTranslate("DesktopMap", "Selected target") : qsTranslate("DesktopMap", "Desktop")
                size: 14
                strong: true
            }
            Txt {
                text: qsTranslate("DesktopMap", "Size in pixels")
                size: 12
                color: Theme.muted
            }
            Txt {
                text: plot.measured ? plot.measured.width + " × " + plot.measured.height : plot.extent.w + " × " + plot.extent.h
                size: 17
                strong: true
            }
            Txt {
                text: qsTranslate("DesktopMap", "X, Y coordinates")
                size: 12
                color: Theme.muted
            }
            Txt {
                text: plot.measured ? plot.measured.x + ", " + plot.measured.y : plot.extent.x + ", " + plot.extent.y
                size: 16
                strong: true
            }
        }
    }
    // Guides mark the measured extent of the complete virtual desktop.
    Item {
        visible: plot.displays.length > 0
        x: plot.leftEdge
        y: plot.topEdge
        width: plot.extent.w * plot.ratio
        height: plot.extent.h * plot.ratio
        Rectangle {
            x: 0
            y: -7
            width: parent.width
            height: 1
            color: plot.ink
            opacity: .5
        }
        Repeater {
            model: [0, 1]
            Rectangle {
                required property int modelData
                x: modelData * parent.width
                y: -10
                width: 1
                height: 7
                color: plot.ink
            }
        }
        Txt {
            anchors.horizontalCenter: parent.horizontalCenter
            y: -28
            text: plot.extent.w + " px"
            size: 12
            color: Theme.muted
        }
    }
    Repeater {
        model: plot.displays
        AbstractButton {
            id: monitor
            required property var modelData
            readonly property var b: modelData.bounds
            readonly property bool chosen: panel.desktopFilter === modelData.id
            objectName: "display-" + modelData.id
            x: plot.leftEdge + (b.x - plot.extent.x) * plot.ratio
            y: plot.topEdge + (b.y - plot.extent.y) * plot.ratio
            width: b.width * plot.ratio
            height: b.height * plot.ratio
            hoverEnabled: true
            activeFocusOnTab: true
            Accessible.name: modelData.label + " · " + b.width + " × " + b.height
            Accessible.description: chosen ? qsTranslate("DesktopMap", "Selected for requests") : qsTranslate("DesktopMap", "Limit requests to this monitor")
            onClicked: panel.restrictDesktop(modelData.id)
            background: Rectangle {
                radius: 4
                color: Qt.tint(Theme.surface, Qt.rgba(plot.ink.r, plot.ink.g, plot.ink.b, monitor.chosen ? .20 : .11))
                border.width: monitor.chosen || monitor.visualFocus ? 3 : 1
                border.color: monitor.visualFocus ? Theme.text : monitor.hovered || monitor.chosen ? Theme.blue : plot.ink
                Behavior on color {
                    ColorAnimation {
                        duration: Theme.motion(monitor, false)
                    }
                }
            }
            contentItem: Item {
                clip: true
                // Draw only the intersection of real OS rectangles with this monitor.
                Repeater {
                    model: [plot.activeWindow, plot.selection?.kind === "window" ? plot.selection : null, plot.request]
                    Rectangle {
                        required property var modelData
                        required property int index
                        readonly property var box: modelData?.bounds
                        visible: !!box
                        x: box ? (box.x - monitor.b.x) * plot.ratio : 0
                        y: box ? (box.y - monitor.b.y) * plot.ratio : 0
                        width: box ? box.width * plot.ratio : 0
                        height: box ? box.height * plot.ratio : 0
                        readonly property color ink: index === 0 ? Theme.green : index === 1 ? Theme.blue : Theme.amber
                        border.color: ink
                        border.width: index === 0 ? 1 : 2
                        color: Qt.rgba(ink.r, ink.g, ink.b, .08)
                        Rectangle {
                            width: parent.width
                            height: Math.min(4, parent.height)
                            color: parent.ink
                        }
                    }
                }
                Column {
                    anchors.left: parent.left
                    anchors.top: parent.top
                    anchors.margins: 6
                    visible: parent.width >= 95 && parent.height >= 48
                    spacing: 2
                    Txt {
                        text: monitor.modelData.label
                        strong: true
                        size: 17
                        style: Text.Outline
                        styleColor: Theme.bg
                    }
                    Txt {
                        text: monitor.b.width + " × " + monitor.b.height
                        color: Theme.text
                        size: 13
                        style: Text.Outline
                        styleColor: Theme.bg
                    }
                }
            }
        }
    }
    Column {
        visible: !plot.displays.length
        anchors.centerIn: parent
        spacing: 10
        Glyph {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 46
            height: 46
            symbol: "desktop-focus"
            color: plot.ink
        }
        Txt {
            text: plot.inventoryState === "loading" ? qsTranslate("DesktopMap", "Detecting displays…") : plot.inventoryState === "unavailable" ? qsTranslate("DesktopMap", "Geometry unavailable") : qsTranslate("DesktopMap", "No displays found")
            strong: true
            size: 17
        }
    }
    Row {
        x: 12
        y: plot.height - height - 7
        spacing: 16
        Repeater {
            model: [
                {
                    t: qsTranslate("DesktopMap", "Active window"),
                    v: !!plot.activeWindow,
                    ink: Theme.green
                },
                {
                    t: qsTranslate("DesktopMap", "Selected"),
                    v: !!plot.selection,
                    ink: Theme.blue
                },
                {
                    t: qsTranslate("DesktopMap", "Request target"),
                    v: !!plot.request?.bounds,
                    ink: Theme.amber
                }
            ]
            Row {
                required property var modelData
                visible: modelData.v
                spacing: 5
                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 8
                    height: 8
                    color: modelData.ink
                    radius: 1
                }
                Txt {
                    text: modelData.t
                    size: 12
                    color: Theme.text
                }
            }
        }
    }
}
