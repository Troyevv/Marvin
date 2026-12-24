import QtQuick
import QtQuick.Layouts

Rectangle {
    id: face
    objectName: "assistantSurface"
    readonly property bool narrow: width < 580
    readonly property var tunnel: shell.viaServer ? ({}) : shell.tunnel
    readonly property string phase: shell.activePhase
    readonly property string activity: shell.liveSignal
    readonly property string stateKey: {
        if (!panel.state.pid) return "startup";
        if (phase === "retrying") return "retry";
        if (phase === "degraded" || phase === "disconnected" || activity === "offline") return "offline";
        if (activity !== "idle") return activity;
        if (phase === "unconfigured") return "unconfigured";
        if (phase === "connecting") return "connecting";
        if (shell.connected || phase === "connected" || phase === "recent_activity") return "ready";
        return "idle";
    }
    readonly property string stateText: ({
        startup:"Запуск ядра", retry:"Восстанавливается связь", offline:"Связь прервана",
        alert:panel.state.pending_operation ? "Ожидается ваше решение" : "Требуется внимание",
        listen:"Запрос получен", work:"Выполняется задача", answer:"Ответ доставлен",
        done:"Запрос выполнен", unconfigured:"Ожидание подключения", connecting:"Подключение к ChatGPT",
        ready:"Готов к запросу", idle:"Ожидание данных о связи"
    })[stateKey]
    property color signalInk: {
        if (stateKey === "offline") return Theme.warm ? "#b49b8c" : "#94a2b6";
        if (stateKey === "alert" || stateKey === "retry") return Theme.warm ? "#ff9366" : "#edb078";
        if (stateKey === "done") return Theme.green;
        if (stateKey === "unconfigured" || stateKey === "idle") return Theme.warm ? "#dda66f" : "#a0c8ea";
        return Theme.warm ? "#ffc173" : "#abddff";
    }
    Behavior on signalInk { ColorAnimation { duration: Theme.motion(face,true); easing.type: Theme.easing } }
    readonly property real strength: ({
        startup:.65, retry:.9, offline:.22, alert:1.25, listen:1.34, work:1.45, answer:1.28,
        done:1,unconfigured:.83,connecting:1.04,ready:1,idle:.65
    })[stateKey] || 1
    readonly property color field: Theme.warm ? "#1d1712" : "#101e2d"
    implicitHeight: content.implicitHeight + 16
    radius: 12
    color: field
    gradient: Gradient {
        GradientStop { position: 0; color: Theme.warm ? "#271d16" : "#172a3e" }
        GradientStop { position: .16; color: face.field }
        GradientStop { position: .60; color: face.field }
        GradientStop { position: 1; color: Theme.warm ? "#1a1714" : "#121d29" }
    }
    ColumnLayout {
        id: content
        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: 12; anchors.rightMargin: anchors.leftMargin
        spacing: 0
        RowLayout {
            Layout.fillWidth: true
            Brand { Layout.preferredHeight: face.narrow ? 25 : 30; Layout.preferredWidth: face.narrow ? 133 : 164 }
            Item { Layout.fillWidth: true }
            MarvinButton {
                id: diagnostics
                objectName: "assistantDiagnostics"
                variant: "link"; typeSize: 13; ink: Theme.muted
                text: "Диагностика"; glyph: details.expanded ? "minus" : "caret-down"
                onClicked: details.expanded = !details.expanded
            }
        }
        Item {
            id: berth
            objectName: "assistantWaveSlot"
            Layout.fillWidth: true
            Layout.preferredHeight: panel.preferences.petPresentation === "waveform" ? (face.narrow ? 44 : 58) : 128
            Layout.topMargin: 4
            Loader {
                id: resident
                objectName: "petLoader"
                anchors.fill: parent
                readonly property bool inViewport: {
                    const view = shell.briefingScroll;
                    const top = face.mapToItem(view.contentItem, 0, 0).y + content.y + berth.y;
                    return top < view.contentY + view.height && top + height > view.contentY;
                }
                active: visible && pets.exposed && shell.page === "overview" && !shell.booting
                        && !shell.firstExposure && panel.preferences.petPresentation === "pet" && inViewport
                asynchronous: true
                source: "PetSurface.qml"
                onActiveChanged: if (!active) pets.select("", false)
            }
            SignalStage {
                id: wave
                objectName: "liveAssistant"
                readonly property bool flying: shell.booting && !!shell.openingArt
                readonly property real mix: flying ? shell.landing : 1
                readonly property var art: shell.openingArt
                readonly property real formation: flying ? (art?.ribbonFormation || 0) : 1
                readonly property rect destination: {
                    // Mapping on each landing frame includes page margins, zoom, scroll and window resizes.
                    if (!flying) return Qt.rect(0, 0, berth.width, berth.height);
                    return berth.mapToItem(shell.flightLayer, 0, 0, berth.width, berth.height);
                }
                parent: flying ? shell.flightLayer : berth
                x: flying ? destination.x * mix : 0
                y: flying ? destination.y * mix : 0
                width: berth.width; height: berth.height
                readonly property real flightX: flying ? (shell.flightLayer.width * (1-mix) + destination.width * mix) / Math.max(1,width) : 1
                readonly property real flightY: flying ? (shell.flightLayer.height * (1-mix) + destination.height * mix) / Math.max(1,height) : 1
                transform: Scale { xScale: wave.flightX; yScale: wave.flightY }
                visible: flying ? formation > 0 : panel.preferences.petPresentation === "waveform"
                opacity: formation
                integrated: true; compact: true; showCaption: false
                mode: face.activity
                openingEpoch: art?.start || 0
                openingAmplitude: art?.ribbonAmplitude || 0
                // Finish forming at the docked amplitude before the page is revealed.
                readonly property real settle: flying ? Math.max(0, Math.min(1, ((art?.age || 0) - (art?.duration || 6.4) + .68) / .68)) : 1
                openingShape: settle * settle * (3 - 2 * settle)
                strokeScale: flying && destination.height > 0 ? flightY * height / destination.height : 1
                signalColor: flying ? Qt.rgba(accent.r + (face.signalInk.r-accent.r)*mix,
                                              accent.g + (face.signalInk.g-accent.g)*mix,
                                              accent.b + (face.signalInk.b-accent.b)*mix, 1) : face.signalInk
                fadeColor: Qt.rgba(face.field.r, face.field.g, face.field.b, mix)
                energy: face.strength
            }
        }
        Txt {
            id: statusLine
            objectName: "assistantActivity"
            Layout.fillWidth: true
            text: face.stateText
            horizontalAlignment: Text.AlignHCenter
            size: face.narrow ? 19 : 23
            font.letterSpacing: Theme.warm ? .4 : -.6
            strong: true
            transform: Translate { id: statusOffset }
            onTextChanged: if (Theme.motion(statusLine,true)) arrival.restart()
            ParallelAnimation {
                id: arrival
                NumberAnimation { target: statusLine; property: "opacity"; from: .35; to: 1; duration: Theme.transition; easing.type: Easing.OutCubic }
                NumberAnimation { target: statusOffset; property: Theme.warm ? "x" : "y"; from: Theme.warm ? 12 : 7; to: 0; duration: Theme.transition; easing.type: Easing.OutCubic }
            }
        }
        Txt {
            objectName: "assistantTaskDescription"
            readonly property var counts: panel.state.counts || ({})
            visible: counts.running > 0 && !!counts.primary_kind
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignHCenter
            color: Theme.blue
            text: visible ? (face.stateKey === "work" ? "" : "Выполняется задача · ") + Theme.job(counts.primary_kind,counts.primary_category) + (counts.running > 1 ? "  ·  ещё " + (counts.running - 1) : "") : ""
        }
        Rectangle {
            Layout.fillWidth: true; Layout.topMargin: 6
            implicitHeight: 1; color: Qt.rgba(face.signalInk.r,face.signalInk.g,face.signalInk.b,.19)
        }
        GridLayout {
            Layout.fillWidth: true; Layout.topMargin: 5
            columns: face.width < 380 ? 1 : 3
            uniformCellWidths: true; columnSpacing: face.narrow ? 8 : 22; rowSpacing: 8
            component Reading: ColumnLayout {
                id: reading
                property string label
                property string value
                property string name: ""
                property color marker: Theme.muted
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                spacing: 3
                RowLayout {
                    Layout.fillWidth: true; spacing: 6
                    Rectangle { implicitHeight: 5; implicitWidth: 5; radius: Theme.warm ? 0 : 3; color: reading.marker }
                    Txt { Layout.fillWidth: true; text: reading.label; size: 12; color: Theme.muted }
                }
                Txt { objectName: reading.name; Layout.fillWidth: true; text: reading.value; size: 14; strong: true }
            }
            Reading { label: "Ядро"; value: panel.state.pid ? "На связи" : "Ожидание"; marker: panel.state.pid ? Theme.green : Theme.muted }
            Reading { label: shell.viaServer ? "Marvin Server" : "Транспорт ChatGPT"; value: shell.connectionLabel; marker: shell.connectionInk }
            Reading {
                label: "Последнее обращение"; name: "lastRemoteRequest"
                value: face.tunnel.last_remote_request ? Theme.observationTime(face.tunnel.last_remote_request) : "Пока не поступало"
                marker: face.tunnel.last_remote_request ? face.signalInk : Theme.muted
            }
        }
        Item {
            id: details
            property bool expanded: false
            property real reveal: expanded ? 1 : 0
            Behavior on reveal { NumberAnimation { duration: Theme.motion(face,true); easing.type: Theme.easing } }
            Layout.fillWidth: true
            Layout.preferredHeight: reveal * diagnosticsBody.implicitHeight
            clip: true
            ColumnLayout {
                id: diagnosticsBody
                width: details.width
                visible: details.reveal > 0
                enabled: details.expanded
                opacity: details.reveal
                spacing: 8
                Rectangle { Layout.fillWidth: true; Layout.topMargin: 14; implicitHeight: 1; color: Theme.border }
                TransportDetails { Layout.fillWidth: true }
                Txt { visible: !!face.tunnel.error; Layout.fillWidth: true; text: face.tunnel.error || ""; color: Theme.amber }
                MarvinButton {
                    objectName: "assistantConnectionAction"
                    variant: "link"; glyph: "gear-six"; text: "Настройки подключения"
                    onClicked: shell.go("settings","",0)
                }
            }
        }
        MarvinButton {
            objectName: "connectionNextAction"; visible: face.tunnel.last_remote_outcome === "permission_denied"
            variant: "link"; glyph: "shield-check"; text: "Проверить разрешения"; Layout.topMargin: 6
            onClicked: shell.go("settings","",1)
        }
    }
}
