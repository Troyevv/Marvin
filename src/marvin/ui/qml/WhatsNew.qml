import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: news
    objectName: "whatsNew"
    required property var window
    readonly property var receipt: panel.state.updates?.whatsNew || ({})
    readonly property bool playing: window.modules.some(m => m.name === "edgpt" && m.game_running === true)
    readonly property bool eligible: !!receipt.pending && window.visible && (window.active || window.returnedFromUpdate) && !window.booting &&
                                     !playing && !panel.preferences.dnd && !panel.decision.kind
    readonly property var summary: panel.state.updates?.result
    property bool details: false
    readonly property bool showingResult: !!summary && !details
    onClosed: details = false
    property string painted: ""
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(showingResult ? 1220 : 780, Math.max(280, window.width - 32))
    height: Math.min(showingResult ? 870 : 740, Math.max(240, window.height - 44))
    padding: width < 520 ? 16 : 26
    modal: false
    focus: showingResult
    closePolicy: Popup.NoAutoClose
    onEligibleChanged: Qt.callLater(maybeOpen)
    onReceiptChanged: Qt.callLater(maybeOpen)
    Component.onCompleted: Qt.callLater(maybeOpen)
    function maybeOpen() {
        if (eligible && receipt.id !== painted && !visible)
            open()
    }
    onOpened: {
        painted = receipt.id
        if (receipt.pending) panel.updateAction("news_seen", painted)
    }
    function groups() {
        const list = []
        for (const row of receipt.rows || []) {
            if (!row.title) continue
            let group = list.find(g => g.name === row.component)
            if (!group) {
                group = {name:row.component, label:row.module, items:[]}
                list.push(group)
            }
            group.items.push(row)
        }
        for (const group of list)
            group.items.sort((a,b) => Number(b.urgent)-Number(a.urgent) || a.category.localeCompare(b.category))
        return list
    }
    background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.border; border.width: 2 }
    contentItem: ColumnLayout {
        spacing: 12
        Loader {
            Layout.fillWidth: true; Layout.fillHeight: true
            active: news.showingResult && news.visible
            visible: active
            sourceComponent: UpdateResult {
                summary: news.summary
                receipt: news.receipt
                onNewsRequested: {
                    if (news.receipt.rows?.length) news.details = true
                    else history.click()
                }
                onNavigate: dest => {
                    news.close()
                    if (dest === "connection" || dest === "storage")
                        news.window.go("settings", "", dest === "storage" ? 3 : 0)
                    else news.window.go("modules", dest === "modules" ? "" : dest, 0)
                }
            }
        }
        RowLayout {
            visible: !news.showingResult
            Layout.fillWidth: true
            Tile { glyph:"package"; ink:Theme.blue; implicitWidth:52; implicitHeight:52 }
            ColumnLayout {
                Layout.fillWidth: true
                Txt { text:qsTranslate("WhatsNew", "What’s new?"); strong:true; size:28; Layout.fillWidth:true }
                Txt { Layout.fillWidth:true; color:Theme.muted; text:(news.receipt.version || "") +
                    (news.receipt.date ? "   ·   "+new Date(news.receipt.date+"T12:00:00Z").toLocaleDateString(Qt.locale(Qt.uiLanguage || "ru_RU"), "d MMMM yyyy") : "") }
            }
        }
        Rectangle { visible: !news.showingResult; Layout.fillWidth:true; implicitHeight:1; color:Theme.border }
        ScrollView {
            id: scroll
            visible: !news.showingResult
            Layout.fillHeight:true; Layout.fillWidth:true
            clip:true; contentWidth:availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width:scroll.availableWidth - 14; spacing:18
                Txt { Layout.fillWidth:true; color:Theme.muted; text:qsTranslate("WhatsNew", "Changes since ")+(news.receipt.previous || "") }
                Repeater {
                    model:news.groups()
                    ReleaseGroup { required property var modelData; block:modelData; showVersions:true; Layout.fillWidth:true }
                }
                Repeater {
                    model:(news.receipt.rows || []).filter(r=>!!r.message)
                    Txt { required property var modelData; Layout.fillWidth:true; text:modelData.version+" · "+modelData.message }
                }
            }
        }
        RowLayout {
            visible:!news.showingResult && news.receipt.pages > 1
            MarvinButton { glyph:"caret-left"; hint:qsTranslate("WhatsNew", "Previous page"); enabled:news.receipt.page > 0;
                onClicked:panel.updateAction("news_page",news.painted+"|"+(news.receipt.page-1)) }
            Txt { text:(1+(news.receipt.page || 0))+" / "+(news.receipt.pages || 1) }
            MarvinButton { glyph:"caret-right"; hint:qsTranslate("WhatsNew", "Next page"); enabled:news.receipt.page+1 < news.receipt.pages;
                onClicked:panel.updateAction("news_page",news.painted+"|"+(news.receipt.page+1)) }
        }
        Rectangle { Layout.fillWidth:true; implicitHeight:1; color:Theme.border }
        Flow {
            Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:8
            MarvinButton { objectName:"continueAfterUpdate"; text:qsTranslate("WhatsNew", "Continue working"); variant: news.showingResult ? "normal" : "primary"; onClicked:news.close() }
            MarvinButton { objectName: "backToUpdateResult"; visible: news.details; text: qsTranslate("WhatsNew", "View result"); onClicked: news.details = false }
            MarvinButton { id: history; visible: !news.showingResult; text:qsTranslate("WhatsNew", "Full history"); glyph:"clock"; onClicked: {
                news.close();panel.updateAction("history","installed|||0|0");news.window.go("releaseHistory","installed",0)
            }}
        }
    }
}
