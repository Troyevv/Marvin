import QtQuick
import QtQuick.Layouts

// The segments count visible categories. Motion only indicates an actual wait.
Item {
    id: dial
    required property int total
    required property int count
    property string caption: ""
    property bool waiting: false
    property color accent: Theme.blue
    implicitWidth: 188
    implicitHeight: 134
    Accessible.role: Accessible.Indicator
    Accessible.name: caption + " " + count + qsTranslate("DotSignal", " of ") + total
    Canvas {
        id: face
        anchors.fill: parent
        property int slots: dial.total
        property int lit: dial.count
        property color ink: dial.accent
        property color track: Theme.border
        property bool warm: Theme.warm
        onSlotsChanged: requestPaint()
        onLitChanged: requestPaint()
        onInkChanged: requestPaint()
        onTrackChanged: requestPaint()
        onWarmChanged: requestPaint()
        onPaint: {
            const c = getContext("2d");
            c.reset();
            const r = Math.min(width / 2 - 12, height / 2 - 8);
            if (r <= 0)
                return;
            c.translate(width / 2, height / 2);
            const start = -Math.PI * 1.28, span = Math.PI * 1.56;
            const n = Math.max(1, slots);
            function arc(rad, a, b, weight, tint) {
                c.beginPath();
                c.arc(0, 0, rad, a, b);
                c.lineWidth = weight;
                c.strokeStyle = tint;
                c.stroke();
            }
            arc(r - 8, start, start + span, 1, track);
            for (let i = 0; i < 36; i++) {
                let a = start + i * span / 35;
                c.beginPath();
                c.moveTo((r + 3) * Math.cos(a), (r + 3) * Math.sin(a));
                let tip = r + (i % 5 === 0 ? 8 : 5);
                c.lineTo(tip * Math.cos(a), tip * Math.sin(a));
                c.strokeStyle = track;
                c.lineWidth = 1;
                c.stroke();
            }
            for (let i = 0; i < n; i++) {
                let a = start + i * span / n;
                arc(r, a + .018, a + span / n - .018, warm ? 5 : 4, i < lit ? ink : track);
            }
        }
    }
    Column {
        anchors.centerIn: parent
        spacing: 0
        Txt {
            anchors.horizontalCenter: parent.horizontalCenter
            text: dial.count + " / " + dial.total
            size: 25
            strong: true
            color: dial.accent
        }
        Txt {
            anchors.horizontalCenter: parent.horizontalCenter
            text: dial.caption
            size: 13
            color: Theme.muted
        }
    }
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 13
        width: 22
        height: 3
        radius: 1
        color: dial.accent
        visible: dial.waiting
        SequentialAnimation on opacity {
            running: dial.waiting && Theme.motion(dial, true) > 0
            loops: Animation.Infinite
            NumberAnimation {
                from: .35
                to: 1
                duration: 650
            }
            NumberAnimation {
                from: 1
                to: .35
                duration: 650
            }
        }
    }
}
