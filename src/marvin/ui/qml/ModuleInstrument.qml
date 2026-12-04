import QtQuick
import QtQuick.Layouts

Rectangle {
    id: instrument
    required property var module
    property string location: ""
    readonly property string kind: Theme.moduleStyle(module.name).instrument
    readonly property bool running: module.state === "running"
    readonly property color ink: Theme.moduleStyle(module.name).ink
    implicitHeight: 72
    color: Qt.tint(Theme.bg, Qt.rgba(ink.r,ink.g,ink.b,.065))
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r,ink.g,ink.b,.18))
    radius: 8
    Loader {
        anchors.fill: parent
        anchors.margins: 10
        sourceComponent: instrument.kind === "hardware" ? hardware : instrument.kind === "navigation" ? navigation : instrument.kind === "display" ? display : instrument.kind === "codex" ? codex : generic
    }
    Component {
        id: hardware
        RowLayout {
            spacing: 12
            ColumnLayout {
                Txt { text: "Нагрузка CPU"; color: instrument.ink; size: 13 }
                Txt { text: instrument.running && panel.hardware.cpu != null ? Math.round(panel.hardware.cpu)+" %" : "Нет отсчётов"; strong: true }
            }
            Chart { Layout.fillWidth:true; Layout.fillHeight:true; grid:false; keys:["cpu"]; points: instrument.running ? panel.hardware.series || [] : [] }
        }
    }
    Component {
        id: navigation
        RowLayout {
            id: deck
            readonly property bool wide: width >= 725
            readonly property var latest: instrument.module.collector?.last_event
            readonly property var snapshots: instrument.module.collector?.sidecars || []
            readonly property string game: instrument.module.game_running === true ? "Игра запущена" :
                instrument.module.game_running === false ? "Игра закрыта" : "Состояние игры неизвестно"
            spacing: wide ? 18 : 9
            Image {
                visible: deck.wide
                Layout.preferredWidth: 136; Layout.preferredHeight: 50
                source: "../art/edgpt-aperture.svg"
                fillMode: Image.PreserveAspectFit
                sourceSize.width: 136 * Screen.devicePixelRatio
                sourceSize.height: 50 * Screen.devicePixelRatio
                Accessible.ignored: true
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 3
                Txt {
                    text: instrument.location || (deck.wide ? "Бортовой регистратор" :
                        deck.latest?.event || "Ожидание событий")
                    size: deck.wide ? 19 : 16; strong: true; Layout.fillWidth: true
                    maximumLineCount: 1; elide: Text.ElideRight
                }
                Txt { text: deck.game; color: Theme.muted; size: 13; Layout.fillWidth: true }
            }
            Rectangle { visible: deck.wide; implicitWidth: 1; Layout.fillHeight: true; color: Theme.border }
            ColumnLayout {
                visible: deck.wide; Layout.fillWidth: true; spacing: 3
                Txt { text: "Последняя запись"; color: Theme.muted; size: 13 }
                Txt { text: deck.latest?.event || "Ожидание событий"; strong: true; Layout.fillWidth: true; maximumLineCount: 1; elide: Text.ElideRight }
            }
            ColumnLayout {
                visible: deck.wide; Layout.preferredWidth: 176; spacing: 3
                Txt { text: "Время приёма"; color: Theme.muted; size: 13 }
                Txt { text: Theme.observationTime(deck.latest?.observed_at); strong: true }
            }
            ColumnLayout {
                visible: deck.width > 1040; Layout.preferredWidth: 175; spacing: 3
                Txt { text: instrument.module.collecting ? "Доступно снимков" : "Снимки при остановке"; color: Theme.muted; size: 13 }
                Txt { text: deck.snapshots.length ? deck.snapshots.filter(s => s.status === "ok").length + " / " + deck.snapshots.length : "—"; strong: true; color: instrument.ink }
            }
        }
    }
    Component {
        id: display
        RowLayout {
            Row {
                Layout.preferredWidth:implicitWidth
                spacing:3
                Repeater {
                    model: instrument.running ? Array.from(Qt.application.screens).slice(0,3) : []
                    Item {
                        required property var modelData
                        width:Math.max(14,Math.min(42,28*modelData.width/Math.max(1,modelData.height)));height:32
                        Rectangle { width:parent.width;height:25;radius:3;color:Theme.bg;border.color:instrument.ink }
                        Rectangle { anchors.horizontalCenter:parent.horizontalCenter;y:25;width:2;height:4;color:instrument.ink }
                        Rectangle { anchors.horizontalCenter:parent.horizontalCenter;y:29;width:14;height:2;color:instrument.ink }
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth:true
                Txt { text:"Захват экрана";strong:true }
                Txt { text:instrument.running && panel.grants.some(g=>g.name==="desktop_capture" && g.enabled) ? "С локальным согласием" : "Доступ закрыт";color:instrument.ink;size:13;Layout.fillWidth:true }
            }
        }
    }
    Component {
        id: codex
        RowLayout {
            spacing: 10
            CodexSignal {
                Layout.preferredWidth: 75; Layout.fillHeight: true
                phase: instrument.running ? "idle" : "off"
            }
            Txt {
                Layout.fillWidth: true; size: 14
                text: !instrument.running ? "App Server остановлен" : instrument.module.ready ? "Готов к запросу" : "Анализ недоступен"
            }
        }
    }
    Component { id:generic; Txt { text:instrument.module.description || instrument.module.title; color:instrument.ink } }
}
