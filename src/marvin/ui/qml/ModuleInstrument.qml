import QtQuick
import QtQuick.Layouts

Rectangle {
    id: instrument
    required property var module
    readonly property string kind: module.name || ""
    readonly property bool running: module.state === "running"
    readonly property color ink: ({system:"#8ccaff", edgpt:"#efb369", desktop:"#c2a9ff"})[kind] || Theme.blue
    implicitHeight: 72
    color: Qt.tint(Theme.bg, Qt.rgba(ink.r,ink.g,ink.b,.065))
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r,ink.g,ink.b,.18))
    radius: 8
    Loader {
        anchors.fill: parent
        anchors.margins: 10
        sourceComponent: instrument.kind === "system" ? hardware : instrument.kind === "edgpt" ? navigation : instrument.kind === "desktop" ? display : generic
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
            Glyph { symbol:"planet";color:instrument.ink;Layout.preferredWidth:32;Layout.preferredHeight:32 }
            ColumnLayout {
                Layout.fillWidth:true
                Txt { text:instrument.module.sections?.location?.value || "Позиция неизвестна"; strong:true;Layout.fillWidth:true }
                Txt { text:instrument.module.sections?.ship?.value || "Нет телеметрии корабля"; color:instrument.ink;size:13;Layout.fillWidth:true }
            }
        }
    }
    Component {
        id: display
        RowLayout {
            Glyph { symbol:"monitor";color:instrument.ink;Layout.preferredWidth:32;Layout.preferredHeight:32 }
            ColumnLayout {
                Layout.fillWidth:true
                Txt { text:"Захват экрана";strong:true }
                Txt { text:instrument.running && panel.grants.some(g=>g.name==="image" && g.enabled) ? "С локальным согласием" : "Доступ закрыт";color:instrument.ink;size:13;Layout.fillWidth:true }
            }
        }
    }
    Component { id:generic; Txt { text:instrument.module.description || instrument.module.title; color:instrument.ink } }
}
