import QtQuick
import QtQuick.Layouts

Item {
    id: rail
    required property int stage
    required property bool working
    required property bool success
    required property bool failed
    required property color ink
    readonly property var labels: [qsTranslate("DesktopPipeline", "Target"), qsTranslate("DesktopPipeline", "Consent"), qsTranslate("DesktopPipeline", "Capture"), qsTranslate("DesktopPipeline", "Response")]
    readonly property var symbols: ["crosshair", "shield-check", "desktop-focus", "arrow-square-out"]
    implicitHeight: 66
    Accessible.role: Accessible.StaticText
    Accessible.name: success ? qsTranslate("DesktopPipeline", "All steps complete") : (working || failed) && stage >= 0 ? (failed ? qsTranslate("DesktopPipeline", "Request stopped: ") : qsTranslate("DesktopPipeline", "Current step: ")) + labels[stage] : qsTranslate("DesktopPipeline", "Waiting for request")
    Row {
        x: rail.width / 8
        y: 19
        Repeater {
            model: 3
            Rectangle {
                required property int index
                width: rail.width / 4
                height: 2
                color: rail.success || index < rail.stage ? rail.ink : Theme.border
                Behavior on color {
                    ColorAnimation {
                        duration: Theme.motion(rail, false)
                    }
                }
            }
        }
    }
    Row {
        anchors.fill: parent
        Repeater {
            model: 4
            Item {
                id: node
                required property int index
                readonly property bool current: rail.stage === index
                readonly property bool reached: rail.success || index < rail.stage || current
                width: rail.width / 4
                height: rail.height
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 4
                    width: 32
                    height: 32
                    radius: Theme.warm ? 5 : 16
                    rotation: Theme.warm ? 45 : 0
                    border.width: node.current ? 2 : 1
                    border.color: node.reached ? rail.ink : Theme.border
                    color: node.reached ? Qt.tint(Theme.surface, Qt.rgba(rail.ink.r, rail.ink.g, rail.ink.b, .17)) : Theme.surface
                    Rectangle {
                        id: halo
                        anchors.fill: parent
                        anchors.margins: -4
                        radius: parent.radius + 2
                        border.color: rail.ink
                        color: "transparent"
                        visible: node.current && rail.working
                        opacity: .6
                        SequentialAnimation on opacity {
                            running: halo.visible && Theme.motion(rail, true) > 0
                            loops: Animation.Infinite
                            NumberAnimation {
                                to: .23
                                duration: 680
                                easing.type: Easing.InOutSine
                            }
                            NumberAnimation {
                                to: .75
                                duration: 680
                                easing.type: Easing.InOutSine
                            }
                        }
                    }
                }
                Glyph {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 11
                    width: 18
                    height: 18
                    symbol: node.current && rail.failed ? "warning" : rail.symbols[index]
                    color: node.reached ? rail.ink : Theme.muted
                }
                Txt {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 44
                    text: rail.labels[index]
                    size: 13
                    strong: node.current
                    color: node.current ? rail.ink : Theme.muted
                }
            }
        }
    }
}
