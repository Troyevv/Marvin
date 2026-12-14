import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ScrollView {
    id: result
    objectName: "updateResult"
    required property var summary
    required property var receipt
    signal navigate(string dest)
    signal newsRequested()
    clip: true
    contentWidth: availableWidth
    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

    function ink(state) {
        return ({ok:Theme.green, ready:Theme.green, partial:Theme.amber, error:Theme.danger, waiting:Theme.blue})[state] || Theme.muted
    }
    GridLayout {
        width: result.availableWidth - 14
        columns: width >= 920 ? 2 : 1
        columnSpacing: 16; rowSpacing: 16
        Card {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            Layout.preferredWidth: 690
            pad: width < 500 ? 12 : 20
            SectionTitle { Layout.fillWidth: true; title: qsTranslate("UpdateResult", "Updates"); glyph: "package" }
            Flow {
                Layout.fillWidth: true; spacing: 12
                Txt { text: qsTranslate("UpdateResult", "Installed   ") + result.summary.current; strong: true }
                Txt { text: qsTranslate("UpdateResult", "Target version   ") + result.summary.target; color: Theme.muted }
                Badge { text: result.summary.channel; ink: Theme.blue }
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: message.implicitHeight + 28
                color: Theme.raised; radius: 8
                Rectangle { width: 4; height: parent.height; radius: 2; color: result.ink(result.summary.status) }
                ColumnLayout {
                    id: message
                    width: parent.width - 36; x: 18; y: 14; spacing: 6
                    Txt { Layout.fillWidth: true; text: result.summary.title; strong: true; size: 23; color: result.ink(result.summary.status) }
                    Txt { Layout.fillWidth: true; text: (result.summary.status === "error" ? "" : result.summary.outcome + ". ") + result.summary.action }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 0
                Repeater {
                    model: result.summary.rows
                    delegate: ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true; spacing: 0
                        RowLayout {
                            Layout.fillWidth: true; Layout.topMargin: 7; Layout.bottomMargin: 7
                            Txt { Layout.fillWidth: true; text: modelData.name }
                            Badge { text: modelData.label; ink: result.ink(modelData.state) }
                        }
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border }
                    }
                }
            }
            Flow {
                Layout.fillWidth: true; spacing: 8
                MarvinButton {
                    objectName: "refreshUpdateResult"
                    text: qsTranslate("UpdateResult", "Retry readiness check"); variant: "primary"
                    onClicked: panel.refreshUpdateResult()
                }
                MarvinButton {
                    visible: result.summary.status !== "error"
                    objectName: "resultNews"
                    text: qsTranslate("UpdateResult", "What’s new")
                    onClicked: result.newsRequested()
                }
                Repeater {
                    model: result.summary.rows.filter((row, i, rows) =>
                        row.dest && rows.findIndex(other => other.dest === row.dest) === i)
                    MarvinButton {
                        required property var modelData
                        objectName: "resultOpen-" + modelData.dest
                        text: ({storage:qsTranslate("UpdateResult", "Data stores"), connection:qsTranslate("UpdateResult", "Connection"), dot:qsTranslate("UpdateResult", "Open Dot")})[modelData.dest] || qsTranslate("UpdateResult", "Open · ") + modelData.name
                        onClicked: result.navigate(modelData.dest)
                    }
                }
            }
            UpdateDiagnostic { report: result.summary.diagnostic }
        }
        Card {
            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
            Layout.preferredWidth: 425
            Txt {
                Layout.fillWidth: true; strong: true; size: 21
                text: result.summary.status === "error" ? qsTranslate("UpdateResult", "Next steps") : qsTranslate("UpdateResult", "Changes in ") + result.summary.current
            }
            Txt {
                Layout.fillWidth: true; color: Theme.muted
                visible: !result.receipt.rows?.length
                text: result.summary.status === "error" ? qsTranslate("UpdateResult", "Open technical details. Copy the report or select text manually. Verify the result before trying installation again.") : qsTranslate("UpdateResult", "See version history for changes.")
            }
            Repeater {
                model: (result.receipt.rows || []).slice(0, 3)
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Glyph { symbol: "check-circle"; color: Theme.blue; Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
                    Txt { Layout.fillWidth: true; text: modelData.title || modelData.message || "" }
                }
            }
        }
    }
}
