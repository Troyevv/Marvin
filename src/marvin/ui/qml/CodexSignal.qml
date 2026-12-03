import QtQuick

// The Local folio is the module mark. The surrounding rails show the channel.
Item {
    id: signal
    property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    property string phase: "idle"
    readonly property bool moving: phase === "active" && Theme.motion(signal, true) > 0
    readonly property real unit: Math.min(width / 230, height / 110)
    Accessible.ignored: true

    Repeater {
        model: [-1, 1]
        Item {
            id: side
            required property int modelData
            anchors.centerIn: parent
            width: parent.width; height: parent.height
            Repeater {
                model: 3
                Rectangle {
                    required property int index
                    readonly property real span: (index === 1 ? 66 : 42) * signal.unit
                    width: span; height: Math.max(1, signal.unit)
                    x: side.width / 2 + (side.modelData > 0 ? 39 * signal.unit : -39 * signal.unit - width)
                    y: side.height / 2 + (index - 1) * 11 * signal.unit
                    color: signal.ink; opacity: signal.phase === "off" ? .2 : .43
                    Rectangle {
                        width: 3 * signal.unit; height: width; radius: width / 2
                        anchors.verticalCenter: parent.verticalCenter
                        x: side.modelData > 0 ? parent.width : -width
                        color: signal.ink
                    }
                }
            }
        }
    }
    Rectangle {
        anchors.centerIn: parent
        width: 70 * signal.unit; height: width
        radius: 16 * signal.unit
        color: Qt.rgba(signal.ink.r, signal.ink.g, signal.ink.b, signal.phase === "off" ? .025 : .065)
        border.color: Qt.rgba(signal.ink.r, signal.ink.g, signal.ink.b, .36)
        rotation: 45
    }
    Glyph {
        anchors.centerIn: parent
        width: 45 * signal.unit; height: width
        symbol: "codex-folio"; color: signal.phase === "off" ? Theme.muted : signal.ink
    }
    Rectangle {
        visible: signal.phase === "active"
        width: 6 * signal.unit; height: width; radius: width / 2
        y: parent.height / 2 - height / 2; color: signal.ink
        x: parent.width / 2 + 40 * signal.unit + position * 65 * signal.unit
        property real position: 0
        NumberAnimation on position {
            running: signal.moving; loops: Animation.Infinite
            from: 0; to: 1; duration: 1350; easing.type: Easing.InOutSine
        }
    }
}
