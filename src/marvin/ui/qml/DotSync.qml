import QtQuick
import QtQuick.Layouts

Item {
    id: sync
    objectName: "dotSyncSurface"
    required property string phase
    // Motion follows only a local read, a pending publication wait or a request
    // recorded by the device. It never indicates remote model execution.
    readonly property bool active: ["reading", "waiting", "pending", "sent", "running"].includes(phase)
    readonly property bool animate: active && Theme.motion(sync, true) > 0
    property bool showMark: true
    property bool compact: false
    implicitWidth: compact ? 48 : 158
    implicitHeight: compact ? 38 : 82
    Accessible.role: Accessible.Indicator
    Accessible.name: ({
            reading: qsTranslate("DotSync", "Reading local data"),
            waiting: qsTranslate("DotSync", "Awaiting publication"),
            pending: qsTranslate("DotSync", "Sending request"),
            sent: qsTranslate("DotSync", "Waiting for response"),
            running: qsTranslate("DotSync", "Recipient confirmed work started"),
            answered: qsTranslate("DotSync", "Response saved")
        })[phase] || "Dot"
    Item {
        anchors.centerIn: parent
        width: parent.width
        height: parent.height
        Repeater {
            model: 2
            Item {
                id: halo
                required property int index
                anchors.centerIn: parent
                width: sync.compact ? 38 : 78 + index * 26
                height: sync.compact ? 29 : 53 + index * 17
                Canvas {
                    anchors.fill: parent
                    property color line: Theme.blue
                    property bool warm: Theme.warm
                    onLineChanged: requestPaint()
                    onPaint: {
                        const c = getContext("2d");
                        c.reset();
                        c.beginPath();
                        const x = width / 2, y = height / 2;
                        if (warm) {
                            c.moveTo(2, y * .64);
                            c.lineTo(x * .62, height - 2);
                            c.lineTo(x * 1.35, height * .79);
                            c.lineTo(width - 2, y * .45);
                            c.lineTo(x * 1.34, height * .16);
                            c.lineTo(x * .67, 2);
                            c.closePath();
                        } else {
                            c.ellipse(2, 2, width - 4, height - 4);
                        }
                        c.strokeStyle = line;
                        c.lineWidth = 1.5;
                        c.stroke();
                    }
                }
                opacity: .31
                SequentialAnimation on opacity {
                    running: sync.animate
                    loops: Animation.Infinite
                    PauseAnimation {
                        duration: halo.index * 180
                    }
                    NumberAnimation {
                        from: .18
                        to: .78
                        duration: Theme.warm ? 430 : 650
                        easing.type: Easing.InOutSine
                    }
                    NumberAnimation {
                        from: .78
                        to: .18
                        duration: 650
                        easing.type: Easing.InOutSine
                    }
                    onRunningChanged: if (!running)
                        halo.opacity = .31
                }
            }
        }
        DotMark {
            visible: sync.showMark
            anchors.centerIn: parent
            width: sync.compact ? 30 : 55
            height: width
        }
    }
}
