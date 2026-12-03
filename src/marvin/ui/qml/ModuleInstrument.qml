import QtQuick
import QtQuick.Layouts

Rectangle {
    id: instrument
    required property var module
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
            Item {
                Layout.preferredWidth:46; Layout.fillHeight:true
                Rectangle { anchors.centerIn:parent; width:36;height:36;radius:18;border.width:1;border.color:instrument.ink;color:"transparent";opacity:.5 }
                Rectangle { anchors.centerIn:parent; width:23;height:23;radius:12;border.color:instrument.ink;color:"transparent";opacity:.65 }
                Glyph { anchors.centerIn:parent; width:15;height:15;symbol:"planet";color:instrument.ink }
                Rectangle { x:parent.width/2+12;y:parent.height/2-14;width:7;height:7;radius:4;border.color:instrument.ink;color:instrument.module.source_available ? instrument.ink : Theme.bg }
            }
            ColumnLayout {
                Layout.fillWidth:true
                Txt { text:instrument.module.sections?.location?.value || "Позиция неизвестна"; strong:true;Layout.fillWidth:true }
                Txt { text:instrument.module.game_running === true ? "Игра запущена" : instrument.module.game_running === false ? "Игра закрыта" : "Сеанс не наблюдается"; color:instrument.ink;size:13;Layout.fillWidth:true }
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
                Txt { text:instrument.running && panel.grants.some(g=>g.name==="image" && g.enabled) ? "С локальным согласием" : "Доступ закрыт";color:instrument.ink;size:13;Layout.fillWidth:true }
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
