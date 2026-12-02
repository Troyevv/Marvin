import QtQuick
import QtQuick.Layouts

Card {
    id: diskPanel
    objectName: "overviewDisks"
    pad: 0; spacing: 0
    Layout.minimumHeight: 258
    RowLayout {
        Layout.fillWidth: true; Layout.margins: 20
        Txt { Layout.fillWidth: true; text: "Накопители"; size: 18; strong: true }
        Glyph { symbol:"hard-drives"; color: Theme.muted }
    }
    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
    ColumnLayout {
        Layout.fillWidth: true; Layout.leftMargin: 21; Layout.rightMargin: 21; Layout.topMargin: 7; Layout.bottomMargin: 19; spacing: 14
        Repeater {
            model: panel.hardware.disks?.length ? panel.hardware.disks : [{}]
            ColumnLayout {
                required property var modelData
                required property int index
                Layout.fillWidth: true; spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    Txt { text: modelData.path?.replace(/\\$/, "") || "Том"; strong: true; size: 14 }
                    Txt { text: modelData.overviewLabel || modelData.label || modelData.type || ""; color: Theme.muted; size: 14; Layout.fillWidth: true }
                    Txt { text: modelData.total != null ? Theme.diskSize(modelData.used).replace(" ГБ","") + " / " + Theme.diskSize(modelData.total) : "Нет данных"; size: 14 }
                }
                Bar { Layout.fillWidth: true; value: modelData.percent || 0; ink: index === 0 ? "#91aaff" : "#a9a0d4" }
                Txt { text: Theme.diskSize(modelData.free) + " свободно"; color: Theme.muted; size: 14 }
            }
        }
    }
    Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: footer.implicitHeight + 22
        color: "#20232b"
        RowLayout {
            id: footer
            anchors.fill: parent
            anchors.leftMargin: 18
            anchors.rightMargin: 18
            spacing: 8
            Glyph { symbol: "lightning"; color: "#b4c3e8"; Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
            Txt { Layout.fillWidth: true; text: "Временные файлы · анализ в R3"; color: Theme.muted; size: 13 }
            Txt { visible: diskPanel.width > 460; text: "Посмотреть план"; color: Theme.muted; size: 13 }
            Glyph { symbol: "caret-right"; color: Theme.muted; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
        }
    }
}
