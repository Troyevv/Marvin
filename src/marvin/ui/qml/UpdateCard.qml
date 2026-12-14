import QtQuick
import QtQuick.Layouts

GridLayout {
    id: card
    objectName: "windowsUpdateCard"
    readonly property var update: panel.state.updates || ({})
    readonly property string phase: update.phase || "idle"
    readonly property string target: update.target || update.knownTarget || ""
    readonly property bool cached: !update.target && !!target
    readonly property bool prepared: phase === "ready"
    readonly property bool fetching: phase === "download"
    readonly property bool failed: phase === "error"
    readonly property bool busy: ["checking", "preflight", "download", "verify", "prepare", "install"].includes(phase)
    readonly property bool bytesVisible: fetching || (failed && update.failedPhase === "download")
    readonly property color accent: failed ? Theme.danger : prepared || phase === "current" ? Theme.green : Theme.blue
    readonly property var story: target ? update.offerStory : update.installedStory
    readonly property var description: ({
        checking: [qsTranslate("UpdateCard", "Checking releases"), qsTranslate("UpdateCard", "Available version will appear next.")],
        available: [qsTranslate("UpdateCard", "Update available"), qsTranslate("UpdateCard", "Review changes and download when ready.")],
        deferred: [qsTranslate("UpdateCard", "Installation deferred"), qsTranslate("UpdateCard", "Resume download whenever convenient.")],
        preflight: [qsTranslate("UpdateCard", "Checking free space"), qsTranslate("UpdateCard", "Package download will start next.")],
        download: [qsTranslate("UpdateCard", "Downloading update"), qsTranslate("UpdateCard", "Next, we’ll verify the signature and files.")],
        verify: [qsTranslate("UpdateCard", "Verifying package"), qsTranslate("UpdateCard", "Next, we’ll prepare local rollback.")],
        prepare: [qsTranslate("UpdateCard", "Preparing update"), qsTranslate("UpdateCard", "You’ll be asked to approve the restart.")],
        ready: [qsTranslate("UpdateCard", "Package verified"), qsTranslate("UpdateCard", "Marvin will close briefly for installation. Restart requires your confirmation.")],
        install: [qsTranslate("UpdateCard", "Handing over installation"), qsTranslate("UpdateCard", "The installation window will open.")],
        current: [qsTranslate("UpdateCard", "Up to date"), qsTranslate("UpdateCard", "You can continue working.")],
        error: [update.failedPhase === "download" ? qsTranslate("UpdateCard", "Package download failed") :
                update.failedPhase === "verify" ? qsTranslate("UpdateCard", "Package rejected") : qsTranslate("UpdateCard", "Update incomplete"),
                qsTranslate("UpdateCard", "Current version still running.")]
    })[phase] || [qsTranslate("UpdateCard", "Checking for updates"), qsTranslate("UpdateCard", "Marvin checks the selected channel automatically.")]
    columns: width < 910 ? 1 : 2
    columnSpacing: 16; rowSpacing: 16
    function mib(n) { return ((n || 0) / 1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), 'f', 1) + qsTranslate("UpdateCard", " MiB") }

    Card {
        Layout.fillWidth: true; Layout.preferredWidth: 710; Layout.alignment: Qt.AlignTop
        pad: width < 480 ? 14 : 18; spacing: 15
        RowLayout {
            Layout.fillWidth: true
            SectionTitle { Layout.fillWidth: true; title: qsTranslate("UpdateCard", "Updates"); titleSize: 22 }
            Txt { visible: parent.width >= 435; text: qsTranslate("UpdateCard", "Channel"); color: Theme.muted }
            Choice {
                objectName: "updateChannel"
                Accessible.name: qsTranslate("UpdateCard", "Update channel")
                enabled: !card.busy && !card.prepared
                model: ["Stable", "Preview"]
                currentIndex: card.update.channel === "Preview" ? 1 : 0
                onActivated: index => panel.updateAction("channel", model[index])
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 14
            Column {
                spacing: 4
                Txt { text: qsTranslate("UpdateCard", "Installed"); color: Theme.muted; size: 14 }
                Txt { objectName: "updateCurrent"; text: card.update.current || marvinVersion; strong: true; size: 17 }
            }
            Txt { visible: !!card.target && parent.width > 410; text: "→"; color: Theme.muted; height: 45; size: 19 }
            Column {
                visible: !!card.target; spacing: 4
                Txt { text: card.cached ? qsTranslate("UpdateCard", "At last check") : qsTranslate("UpdateCard", "Target version"); color: Theme.muted; size: 14 }
                Txt { objectName: "updateTarget"; text: card.target; strong: true; size: 17 }
            }
            Badge { text: card.update.channel || "Stable"; ink: Theme.text }
        }
        Rectangle {
            Layout.fillWidth: true
            color: Theme.raised; radius: 8
            implicitHeight: status.implicitHeight + 28
            Rectangle { width: 4; height: parent.height; radius: 2; color: card.accent }
            ColumnLayout {
                id: status
                x: 18; y: 14; width: parent.width - 36; spacing: 10
                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 410 ? 1 : 2
                    Txt { Layout.fillWidth: true; text: card.description[0]; strong: true; size: 23; color: card.accent }
                    Txt {
                        id: elapsed
                        objectName: "updateElapsed"
                        visible: card.busy && !!card.update.since && card.phase !== "install"
                        property int seconds: 0
                        text: qsTranslate("UpdateCard", "At step ") + seconds + qsTranslate("UpdateCard", " s"); color: Theme.muted; size: 14
                        function refresh() { seconds = panel.updateElapsed(card.update.since || 0) }
                        Timer {
                            running: elapsed.visible && shell.visible
                            interval: 500; repeat: true; triggeredOnStart: true
                            onTriggered: elapsed.refresh()
                        }
                        Connections { target: card; function onUpdateChanged() { if (elapsed.visible) elapsed.refresh() } }
                    }
                }
                Txt {
                    Layout.fillWidth: true; size: 16
                    text: card.update.message || ""
                    visible: !!text && text !== card.description[0]
                }
                Bar {
                    Layout.fillWidth: true; implicitHeight: 9
                    visible: card.bytesVisible && card.update.total > 0
                    value: card.update.total > 0 ? 100 * (card.update.received || 0) / card.update.total : 0
                }
                Txt {
                    objectName: "downloadBytes"
                    visible: card.bytesVisible; Layout.fillWidth: true
                    text: card.mib(card.update.received) + (card.update.total > 0 ? qsTranslate("UpdateCard", " of ") + card.mib(card.update.total) : qsTranslate("UpdateCard", " received"))
                    Accessible.name: (card.update.received || 0) + qsTranslate("UpdateCard", " bytes") + (card.update.total > 0 ? qsTranslate("UpdateCard", " of ") + card.update.total : "")
                }
                Txt { Layout.fillWidth: true; text: card.description[1]; color: Theme.muted }
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            MarvinButton {
                visible: !!card.update.consent && !card.busy && !card.prepared
                variant: "primary"; objectName: "confirmMarvinUpdate"
                text: card.failed ? qsTranslate("UpdateCard", "Retry download") : qsTranslate("UpdateCard", "Download and prepare")
                onClicked: panel.updateAction("install", card.update.consent)
            }
            MarvinButton {
                visible: card.prepared; objectName: "restartPreparedUpdate"; variant: "primary"
                text: qsTranslate("UpdateCard", "Restart and install")
                onClicked: panel.updateAction("restart", card.update.consent)
            }
            MarvinButton {
                objectName: "postponeUpdate"
                visible: card.phase === "available" || (card.prepared && !!card.update.readyPrompt)
                text: qsTranslate("UpdateCard", "Later")
                onClicked: panel.updateAction("later", card.target)
            }
            MarvinButton {
                visible: !card.busy; objectName: "checkMarvinUpdate"; text: qsTranslate("UpdateCard", "Check")
                onClicked: panel.updateAction("check", "")
            }
            MarvinButton {
                objectName: "cancelMarvinUpdate"
                visible: card.fetching || card.prepared
                text: card.fetching ? qsTranslate("UpdateCard", "Cancel download") : qsTranslate("UpdateCard", "Discard prepared update")
                onClicked: panel.updateAction("cancel", "")
            }
        }
        MarvinButton {
            id: transferDetails
            visible: card.fetching || card.phase === "verify" || card.phase === "prepare"
            variant: "link"; checkable: true
            text: checked ? qsTranslate("UpdateCard", "Hide details") : qsTranslate("UpdateCard", "Technical information")
            onVisibleChanged: if (!visible) checked = false
        }
        Txt {
            Layout.fillWidth: true; visible: transferDetails.visible && transferDetails.checked
            text: qsTranslate("UpdateCard", "Received ") + (card.update.received || 0) + qsTranslate("UpdateCard", " bytes")
                  + (card.update.total > 0 ? qsTranslate("UpdateCard", " · Signed size ") + card.update.total + qsTranslate("UpdateCard", " bytes") : "")
            color: Theme.muted
        }
        UpdateDiagnostic { visible: !!card.update.diagnostic; report: card.update.diagnostic || "" }
        Txt {
            visible: !!card.update.checked; Layout.fillWidth: true
            text: qsTranslate("UpdateCard", "Last check · ") + (card.update.checked || ""); color: Theme.muted; size: 13
        }
        MarvinButton {
            objectName: "openUpdateResult"
            visible: !!card.update.result
            text: qsTranslate("UpdateCard", "Installation result")
            onClicked: shell.showUpdateResult()
        }
    }
    Card {
        Layout.fillWidth: true; Layout.preferredWidth: 430; Layout.alignment: Qt.AlignTop
        Txt { Layout.fillWidth: true; text: card.target ? qsTranslate("UpdateCard", "Changes in ") + card.target : qsTranslate("UpdateCard", "Version history"); strong: true; size: 20 }
        Repeater {
            model: (card.story?.rows || []).slice(0, 2)
            RowLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 10
                Txt { Layout.alignment: Qt.AlignTop; text: "•"; color: modelData.urgent ? Theme.amber : Theme.blue; strong: true }
                Txt { Layout.fillWidth: true; text: modelData.title || modelData.message || ""; size: 16 }
            }
        }
        Txt {
            Layout.fillWidth: true; visible: !!text; color: Theme.amber; size: 14
            text: (card.target ? card.update.offerNotice : card.update.installedNotice) || ""
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            MarvinButton {
                visible: !!card.target; objectName: "openOfferHistory"
                text: qsTranslate("UpdateCard", "View changes"); glyph: "list-checks"
                onClicked: shell.showChanges("offer")
            }
            MarvinButton {
                objectName: "openInstalledHistory"; variant: "link"; text: qsTranslate("UpdateCard", "Version history"); glyph: "clock"
                onClicked: shell.showChanges("installed")
            }
        }
    }
}
