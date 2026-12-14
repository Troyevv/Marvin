import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: group
    property bool showVersions: false
    function categoryInk(kind) {
        return ({important:Theme.amber, known_issue:Theme.danger, new:Theme.green,
                 improved:"#9dcdf2", fixed:"#cbb8ef"})[kind] || Theme.text
    }
    function symbol(name) {
        return ({edgpt:"edgpt-emblem", codex:"codex-branch", system:"cpu",
                 desktop:"desktop-focus", core:"package"})[name] || "cube"
    }

    required property var block
    Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
    spacing: 10
    RowLayout {
        spacing: 10
        DotMark { visible: group.block.name === "dot"; Layout.preferredWidth: 29; Layout.preferredHeight: 29 }
        Glyph { visible: group.block.name !== "dot"; symbol: group.symbol(group.block.name); color: Theme.moduleStyle(group.block.name).ink; Layout.preferredWidth: 27; Layout.preferredHeight: 27 }
        Txt { text: group.block.label; strong: true; size: 20; color: Theme.moduleStyle(group.block.name).ink }
    }
    Repeater {
        model: group.block.items
        delegate: ColumnLayout {
            required property var modelData
            Layout.fillWidth: true; Layout.bottomMargin: 7; spacing: 4
            RowLayout {
                spacing: 7
                Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 3; color: group.categoryInk(modelData.kind) }
                Badge { visible: !!modelData.urgent; text: qsTranslate("ReleaseGroup", "Important"); ink: Theme.amber }
                Txt { Layout.fillWidth: true; text: (group.showVersions ? modelData.version + "   ·   " : "") + modelData.category + (modelData.flags ? "   ·   " + modelData.flags : ""); strong: true; size: 17; color: group.categoryInk(modelData.kind) }
            }
            Txt { Layout.fillWidth: true; text: modelData.title; strong: true; size: 18 }
            Txt { objectName: "historyDetail"; Layout.fillWidth: true; text: modelData.detail; size: 18; color: Theme.text }
        }
    }
}

