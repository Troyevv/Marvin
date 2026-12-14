import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: win
    visible: true
    flags: Qt.Window
    width: 760
    height: 610
    minimumWidth: 540
    minimumHeight: 450
    color: Theme.bg
    title: qsTranslate("PrTesting", "Marvin · PR Testing")
    property var selected: panel.builds[choice.currentIndex] || null
    property bool returning: false
    property bool browsing: false
    property string localResult: ""
    function summary() {
        localResult = selected ? panel.reviews.summary(choice.currentIndex) : ""
    }
    onSelectedChanged: summary()
    Connections {
        target: panel.reviews
        function onChanged() { win.summary() }
    }
    property string reportText: ""
    property string feedback: ""
    readonly property bool reviewing: !!panel.current && !browsing && !panel.ready
    readonly property bool catalog: !returning && !reportText && !panel.complete && !reviewing
    function top() { scroll.contentItem.contentY = 0 }
    function openReport(text) {
        feedback = ""
        reportText = text
        top()
        copyButton.forceActiveFocus()
    }
    function reveal(item) {
        const area = scroll.contentItem
        if (!item || !item.visible || !item.activeFocus) return
        let owner = item
        while (owner && owner !== area) owner = owner.parent
        if (!owner) return
        const y = item.mapToItem(area.contentItem, 0, 0).y
        if (y < area.contentY) area.contentY = Math.max(0, y - 6)
        else if (y + item.height > area.contentY + area.height)
            area.contentY = Math.min(y, y + item.height - area.height + 6)
    }
    function followFocus() { Qt.callLater(reveal, activeFocusItem) }
    onActiveFocusItemChanged: followFocus()
    Connections {
        target: scroll.contentItem
        function onContentHeightChanged() { win.followFocus() }
        function onHeightChanged() { win.followFocus() }
    }
    onReviewingChanged: top()
    onReturningChanged: top()
    readonly property bool problem: !!panel.diagnostic
    onClosing: function(event) {
        panel.reviews.flush()
        if (panel.active) {
            event.accepted = false
            returning = false
            win.showMinimized()
        } else if (panel.canCancel) {
            panel.cancel()
        }
    }
    Connections {
        target: panel
        function onChanged() {
            if (!panel.current) win.browsing = false
            if (panel.complete) {
                win.returning = false
                if (win.visibility === Window.Minimized) win.showNormal()
            }
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: win.width < 630 ? 14 : 22
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Txt {
                Layout.fillWidth: true
                text: qsTranslate("PrTesting", "PR Testing")
                strong: true; size: win.width < 650 ? 18 : 23; color: Theme.blue
            }
            MarvinButton {
                objectName: "browsePr"
                text: win.browsing ? qsTranslate("PrTesting", "Review") : qsTranslate("PrTesting", "Other builds")
                visible: !!panel.current && !win.returning && !panel.ready && !win.reportText
                enabled: !panel.busy
                onClicked: win.browsing = !win.browsing
            }
            MarvinButton {
                text: qsTranslate("PrTesting", "Refresh details"); glyph: "arrows-clockwise"
                visible: !panel.complete && !win.returning && !panel.ready && !win.reportText
                enabled: !panel.busy
                onClicked: panel.refresh()
            }
        }
        Card {
            visible: !!panel.current
            Layout.fillWidth: true
            pad: 14; spacing: 6
            Txt { Layout.fillWidth: true; text: panel.current; strong: true; color: Theme.blue }
            Txt {
                Layout.fillWidth: true
                text: win.returning ? qsTranslate("PrTesting", "Testing will end and Marvin will open the original profile. Changes in the copy stay separate.")
                      : qsTranslate("PrTesting", "Closing minimises PR Testing. The test continues. Production updates resume after returning.")
                color: Theme.muted
            }
        }
        ScrollView {
            id: scroll
            objectName: "prScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: scroll.availableWidth - 10
                spacing: 12
                Card {
                    Layout.fillWidth: true
                    visible: !!win.reportText
                    Txt { text: qsTranslate("PrTesting", "Report to share with Codex"); strong: true; size: 18 }
                    Txt {
                        Layout.fillWidth: true; color: Theme.muted
                        text: qsTranslate("PrTesting", "Review before sharing. Marvin sends nothing automatically.")
                    }
                    ReviewText {
                        objectName: "reviewReportText"
                        Accessible.name: qsTranslate("PrTesting", "Report text")
                        readOnly: true
                        text: win.reportText
                    }
                }
                Card {
                    visible: win.problem && !win.reportText
                    Layout.fillWidth: true
                    pad: 15; spacing: 8
                    border.color: Theme.danger
                    Txt {
                        Layout.fillWidth: true
                        text: panel.unconfirmed ? qsTranslate("PrTesting", "Return unconfirmed")
                              : panel.complete ? qsTranslate("PrTesting", "Test finished") : qsTranslate("PrTesting", "Could not prepare build")
                        strong: true; size: 18; color: Theme.danger
                    }
                    Txt { Layout.fillWidth: true; text: panel.status; Accessible.role: Accessible.StaticText }
                    UpdateDiagnostic { report: panel.diagnostic; accessibleTitle: qsTranslate("PrTesting", "PR Testing diagnostics") }
                }
                PrReview {
                    visible: win.reviewing && !win.returning && !win.reportText
                    onOpenReport: body => win.openReport(body)
                }
                Choice {
                    objectName: "prChoice"
                    id: choice
                    Layout.fillWidth: true
                    visible: win.catalog && count > 0
                    Accessible.name: qsTranslate("PrTesting", "Pull request or saved build")
                    model: panel.builds.map(row => "#" + row.pr + (row.cached ? qsTranslate("PrTesting", " · cache ") + row.build.revision.slice(0, 9) : "") + " · " + row.title)
                    enabled: !panel.busy && !panel.ready
                }
                Card {
                    visible: win.catalog && !!win.selected
                    Layout.fillWidth: true
                    pad: 16; spacing: 6
                    Txt { Layout.fillWidth: true; strong: true; size: 17; text: win.selected?.title || "" }
                    Txt {
                        Layout.fillWidth: true
                        visible: !!win.selected?.build
                        text: (win.selected?.build?.name || "").split("-Windows")[0].replace("Marvin-v", "")
                        color: Theme.blue
                    }
                    Txt { visible: !!win.selected?.head; Layout.fillWidth: true; text: "Head   " + (win.selected?.head || "—"); color: Theme.muted }
                    Txt { visible: !!win.selected?.head; Layout.fillWidth: true; text: "Merge   " + (win.selected?.merge || "—"); color: Theme.muted }
                    Txt {
                        Layout.fillWidth: true
                        objectName: "prBuildStatus"
                        text: win.selected ? win.selected.reason + (win.selected.build
                              ? (win.selected.build.revision === win.selected.head ? " · head · " : " · merge · ")
                              + Theme.observationTime(win.selected.build.date) : "") : ""
                        color: win.selected?.ready ? Theme.green : Theme.amber
                    }
                    Txt {
                        Layout.fillWidth: true
                        visible: !!win.localResult
                        text: qsTranslate("PrTesting", "Local testing · ") + win.localResult
                        strong: true; color: win.localResult === qsTranslate("PrTesting", "Received") && win.selected?.ready ? Theme.green : Theme.amber
                    }
                    MarvinButton {
                        text: qsTranslate("PrTesting", "Changes on GitHub"); variant: "link"; glyph: "arrow-square-out"
                        onClicked: Qt.openUrlExternally("https://github.com/Troyevv/Marvin/pull/" + win.selected.pr + "/files")
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: win.catalog && !!win.selected && !win.selected.historyOnly
                    text: qsTranslate("PrTesting", "This build gets a temporary profile copy with permissions. Dot Events and manual requests are unavailable. Production subscriptions may expire. Older builds support local mode only.")
                    color: Theme.muted
                }
                Card {
                    visible: win.catalog && !!win.selected && !win.selected.historyOnly
                    Layout.fillWidth: true
                    pad: 16; spacing: 8
                    Txt { Layout.fillWidth: true; text: qsTranslate("PrTesting", "What to test"); strong: true; size: 17 }
                    Txt {
                        objectName: "prChecklistPreview"
                        Layout.fillWidth: true
                        text: !win.selected ? "" : !win.selected.checklist
                              ? qsTranslate("PrTesting", "No checklist saved for this build.")
                              : win.selected.checklist.length
                                ? "•  " + win.selected.checklist.join("\n•  ")
                                : qsTranslate("PrTesting", "No user acceptance items in PR description.")
                        color: win.selected?.checklist?.length ? Theme.text : Theme.muted
                    }
                }
                PrHistory {
                    number: win.reviewing ? panel.reviews.form.number || 0 : win.selected?.pr || 0
                    visible: number > 0 && !win.returning && !win.reportText && !panel.complete
                    onOpenReport: body => win.openReport(body)
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: !!win.reportText
            MarvinButton {
                id: copyButton
                objectName: "copyReview"
                text: qsTranslate("PrTesting", "Copy report"); variant: "primary"
                onClicked: win.feedback = panel.copyUpdateDiagnostic(win.reportText)
                           ? qsTranslate("PrTesting", "Report copied") : qsTranslate("PrTesting", "Clipboard unavailable. Select text manually.")
            }
            MarvinButton {
                objectName: "closeReviewReport"
                text: qsTranslate("PrTesting", "Close report")
                onClicked: { win.reportText = ""; win.top() }
            }
            Txt { Layout.fillWidth: true; text: win.feedback; color: Theme.blue }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: !win.reportText && (panel.reviews.pendingSave || win.reviewing && !!panel.reviews.form.number)
            Txt {
                Layout.fillWidth: true; size: 14; Accessible.role: Accessible.StaticText
                text: panel.reviews.notice; color: panel.reviews.failed ? Theme.danger : Theme.muted
            }
            MarvinButton {
                visible: panel.reviews.failed
                text: qsTranslate("PrTesting", "Retry save"); onClicked: panel.reviews.flush()
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !!panel.caution
            text: panel.caution; color: Theme.amber
        }
        Txt {
            Layout.fillWidth: true
            visible: !win.returning && (!win.problem || panel.busy) && !!panel.status && panel.status !== panel.current
            text: panel.status
            strong: panel.ready || panel.complete
            color: panel.ready || panel.complete && !panel.unconfirmed ? Theme.green : Theme.text
            Accessible.role: Accessible.StaticText
        }
        RowLayout {
            visible: panel.canCancel && panel.length > 0
            Layout.fillWidth: true
            Rectangle {
                Layout.fillWidth: true
                height: 6; radius: 3; color: Theme.raised
                Rectangle { height: parent.height; radius: 3; color: Theme.blue; width: panel.length ? parent.width * panel.downloaded / panel.length : 0 }
            }
            Txt { text: (panel.downloaded/1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1) + qsTranslate("PrTesting", " of ") + (panel.length/1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1) + qsTranslate("PrTesting", " MiB") }
        }
        Flow {
            visible: !win.reportText
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            MarvinButton {
                objectName: "confirmPr"
                visible: win.catalog && !panel.canCancel && !win.selected?.historyOnly
                enabled: !!win.selected?.canLaunch && !panel.busy
                variant: "primary"
                text: panel.ready ? qsTranslate("PrTesting", "Start PR #") + win.selected?.pr
                      : win.selected?.cached && !win.selected.ready ? qsTranslate("PrTesting", "Prepare from cache") : qsTranslate("PrTesting", "Prepare build")
                onClicked: panel.ready ? panel.confirm() : panel.accept(choice.currentIndex)
            }
            MarvinButton {
                objectName: "cancelPr"
                visible: panel.canCancel || panel.ready && !panel.busy
                text: panel.canCancel ? qsTranslate("PrTesting", "Cancel preparation") : qsTranslate("PrTesting", "Cancel launch")
                onClicked: panel.cancel()
            }
            MarvinButton {
                objectName: "returnProduct"
                visible: !!panel.current && !panel.ready
                enabled: !panel.busy
                text: win.returning ? qsTranslate("PrTesting", "Confirm return") : qsTranslate("PrTesting", "Return to production…")
                variant: win.returning ? "primary" : "normal"
                onClicked: {
                    if (win.returning) {
                        win.returning = false
                        panel.restore()
                    } else win.returning = true
                }
            }
            MarvinButton {
                visible: win.returning
                text: qsTranslate("PrTesting", "Continue test")
                onClicked: win.returning = false
            }
            MarvinButton {
                visible: panel.unconfirmed
                enabled: !panel.busy
                text: qsTranslate("PrTesting", "Check return via shortcut")
                variant: "primary"
                onClicked: panel.retryReturn()
            }
            MarvinButton {
                visible: panel.hasReport && !win.returning
                text: qsTranslate("PrTesting", "Technical report")
                onClicked: panel.report()
            }
            MarvinButton { visible: panel.complete; text: qsTranslate("PrTesting", "Close"); onClicked: win.close() }
        }
    }
}
