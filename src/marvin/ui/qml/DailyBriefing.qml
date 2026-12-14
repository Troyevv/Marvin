import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: daily
    objectName: "dailyBriefing"
    spacing: 18
    property alias dotBerth: companionSlot
    function revealAt(start, end) {
        return shell.dotPassage.moving ? shell.dotPassage.stage(start,end) : 1;
    }
    property date clock: new Date()
    readonly property var snapshot: panel.dot
    readonly property var report: snapshot.report || ({})
    readonly property string serializedCards: JSON.stringify(report.cards || [])
    readonly property var cards: JSON.parse(serializedCards)
    readonly property var shown: snapshot.preferences?.categories || Object.keys(Categories.labels())
    readonly property bool stale: !!report.valid_until && Date.parse(report.valid_until) <= clock.getTime()
    readonly property var history: snapshot.history || []
    readonly property var received: history.find(r => r.id === report.briefing_id)?.received
    readonly property bool wide: width >= 820
    readonly property string status: {
        if (panel.dotReadFailed)
            return report.briefing_id ? qsTranslate("DailyBriefing", "Last saved summary") : qsTranslate("DailyBriefing", "Summary unavailable");
        if (shell.waitingBriefing) {
            if (generation.state === "waiting_permission") return qsTranslate("DailyBriefing", "Permission required");
            if (generation.state === "waiting_registration") return qsTranslate("DailyBriefing", "Waiting for connection");
            return qsTranslate("DailyBriefing", "Waiting for publication");
        }
        if (!report.briefing_id) return qsTranslate("DailyBriefing", "No publications yet");
        if (stale) return qsTranslate("DailyBriefing", "Summary out of date");
        return shell.selectedBriefing ? qsTranslate("DailyBriefing", "Past summary") : qsTranslate("DailyBriefing", "Latest summary");
    }
    readonly property var generation: panel.dot.generation || ({})
    readonly property bool inFlight: ["waiting","waiting_registration","waiting_permission","sending","retry","delivered","running"].includes(generation.state)
    readonly property bool superseded: !!report.briefing_id && !stale && !inFlight
        && Date.parse(received) >= (generation.created || 0) * 1000
    readonly property string generationLabel: snapshot.state === "pr_testing" ? Categories.isolated() : shell.selectedBriefing || superseded ? "" : ({
        waiting: qsTranslate("DailyBriefing", "Request queued"),
        waiting_registration: qsTranslate("DailyBriefing", "Waiting for recipient registration. Check the briefing connection in Dot settings."),
        waiting_permission: qsTranslate("DailyBriefing", "A briefing request requires local permission for Dot events."),
        sending: qsTranslate("DailyBriefing", "Sending request"), retry: qsTranslate("DailyBriefing", "Delivery unconfirmed · retrying"),
        delivered: qsTranslate("DailyBriefing", "Request delivered · awaiting publication"), running: qsTranslate("DailyBriefing", "Dot started preparing the briefing"),
        failed: qsTranslate("DailyBriefing", "Request delivery failed"), expired: generation.attempts === 0 ? qsTranslate("DailyBriefing", "Timed out before sending. Check the connection and refresh the briefing.") : qsTranslate("DailyBriefing", "Publication timed out"),
        recipient_changed: qsTranslate("DailyBriefing", "Recipient changed · refresh the briefing"), cancelled: qsTranslate("DailyBriefing", "Request cancelled"),
        published: qsTranslate("DailyBriefing", "Requested briefing published"), late: qsTranslate("DailyBriefing", "Briefing arrived late")
    })[generation.state] || ""
    property real editionOpacity: 1
    property string selectedCategory: ""
    function selectCategory(category) {
        selectedCategory = category;
        const index = cards.findIndex(c => c.category === category);
        Qt.callLater(() => {
            const item = index < 0 ? missing : stories.itemAt(index);
            if (item) { item.forceActiveFocus(Qt.OtherFocusReason); shell.scrollBriefingTo(item, true); }
        });
    }
    property bool allHistory: false
    readonly property string edition: report.briefing_id || ""
    // Associate the swapped frame with the edition present before scene synchronization.
    readonly property string paintEdition: visible && width > 0 && height > 0 && shell.visible && shell.visibility !== Window.Minimized
        && shell.page === "briefing" && !shell.booting && !shell.dotPassage.moving
        && cards.length && !report.displayed_at ? edition : ""
    property string preparedEdition: ""
    property string submittedEdition: ""
    property string failedEdition: ""
    function requestEditionFrame() {
        if (paintEdition && submittedEdition !== paintEdition)
            shell.update();
    }
    onPaintEditionChanged: {
        preparedEdition = "";
        // Eligibility may change after layout/animation has posted the last frame.
        // Ask for scene rendering, then wait for the real swap below.
        Qt.callLater(requestEditionFrame);
    }
    Connections {
        target: daily.paintEdition && daily.submittedEdition !== daily.paintEdition ? shell : null
        function onAfterAnimating() { daily.preparedEdition = daily.paintEdition }
        function onFrameSwapped() {
            const id = daily.paintEdition;
            if (!id || daily.preparedEdition !== id || daily.submittedEdition === id) return;
            // Disconnecting cannot retract a queued swap. Reserve this edition
            // before calling the panel, including during reentrant GUI delivery.
            daily.submittedEdition = id;
            if (!panel.confirmBriefingFrame(id) && daily.submittedEdition === id)
                daily.submittedEdition = "";
        }
    }
    Connections {
        target: panel
        function onBriefingFrameFailed(edition) {
            if (edition === daily.submittedEdition)
                daily.failedEdition = edition;
        }
        function onDotLoaded(action) {
            // A read can have started before the receipt write. Only retry a failed write.
            if (action === "read" && daily.paintEdition && daily.failedEdition === daily.paintEdition) {
                daily.failedEdition = "";
                daily.submittedEdition = "";
                daily.preparedEdition = "";
                Qt.callLater(daily.requestEditionFrame);
            }
        }
    }
    onEditionChanged: if (edition && !shell.dotPassage.moving && Theme.motion(daily, true) > 0)
        reveal.restart()
    NumberAnimation {
        id: reveal
        target: daily
        property: "editionOpacity"
        from: .25
        to: 1
        duration: Theme.motion(daily, true)
        easing.type: Theme.easing
    }
    Timer {
        running: daily.visible
        interval: 1000
        repeat: true
        onTriggered: daily.clock = new Date()
    }
    Shortcut {
        sequence: "Escape"
        context: Qt.WindowShortcut
        enabled: daily.visible && shell.active && !shell.booting
        onActivated: shell.closeBriefing()
    }
    Heading {
        Layout.fillWidth: true
        title: qsTranslate("DailyBriefing", "Daily briefing")
        MarvinButton {
            text: shell.waitingBriefing ? qsTranslate("DailyBriefing", "Skip") : qsTranslate("DailyBriefing", "Overview")
            glyph: "caret-right"
            hint: "Esc"
            onClicked: shell.closeBriefing()
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: daily.generationLabel; color: Theme.muted }
        MarvinButton {
            objectName: "refreshDailyBriefing"
            text: qsTranslate("DailyBriefing", "Refresh briefing"); glyph: "arrows-clockwise"; enabled: shell.dotEnabled && daily.snapshot.state !== "pr_testing" && !daily.inFlight
            onClicked: { shell.selectedBriefing = ""; panel.dotAction("refresh_briefing", "", {}); }
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: panel.dotReadFailed
        warning: true
        message: qsTranslate("DailyBriefing", "Could not refresh device information.")
        MarvinButton {
            text: qsTranslate("DailyBriefing", "Retry")
            glyph: "arrows-clockwise"
            onClicked: panel.dotAction("read", shell.selectedBriefing, {})
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: hero.implicitHeight + 48
        radius: 12
        border.color: Theme.border
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop {
                position: 0
                color: Theme.selected
            }
            GradientStop {
                position: .72
                color: Theme.surface
            }
        }
        DotField {
            anchors {
                right: parent.right
                top: parent.top
                bottom: parent.bottom
                margins: 1
            }
            width: Math.min(parent.width * .50, 550)
            visible: daily.wide
        }
        GridLayout {
            id: hero
            anchors {
                verticalCenter: parent.verticalCenter
                left: parent.left
                right: parent.right
                margins: 24
            }
            columns: daily.wide ? 3 : 1
            columnSpacing: 30
            rowSpacing: 14
            ColumnLayout {
                Layout.preferredWidth: daily.wide ? 320 : 160
                spacing: 3
                RowLayout {
                    Item {
                        id: companionSlot
                        objectName: "dailyDotBerth"
                        Layout.preferredWidth: 68
                        Layout.preferredHeight: 68
                    }
                    Txt {
                        text: "Dot"
                        size: 18
                        strong: true
                    }
                }
                Txt {
                    opacity: daily.revealAt(.62,.80)
                    text: daily.clock.toLocaleDateString(Qt.locale(Qt.uiLanguage || "ru_RU"), "dddd, d MMMM yyyy")
                    size: 16
                    color: Theme.blue
                    font.capitalization: Font.Capitalize
                }
                Txt {
                    opacity: daily.revealAt(.60,.78)
                    text: Qt.formatTime(daily.clock, "HH:mm:ss")
                    size: daily.wide ? 76 : 48
                    font.letterSpacing: -1.6
                    strong: true
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8
                opacity: daily.revealAt(.66,.84)
                RowLayout {
                    Glyph {
                        symbol: shell.waitingBriefing ? "timer" : daily.stale ? "clock-counter-clockwise" : daily.report.briefing_id ? "check-circle" : "archive"
                        color: daily.stale ? Theme.amber : Theme.blue
                    }
                    Txt {
                        text: daily.status
                        size: daily.wide ? 24 : 21
                        strong: true
                        Layout.fillWidth: true
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.muted
                    text: daily.report.generated_at ? qsTranslate("DailyBriefing", "Created ") + Categories.stamp(daily.report.generated_at) + qsTranslate("DailyBriefing", " device time · Edition time zone ") + daily.report.timezone : panel.dotReadFailed ? qsTranslate("DailyBriefing", "Lost connection to briefing storage.") : !daily.snapshot.enabled ? qsTranslate("DailyBriefing", "Dot is off. No briefings saved on this device.") : qsTranslate("DailyBriefing", "The summary will appear when the recipient publishes it via Gateway.")
                }
                Rectangle {
                    visible: !!daily.report.valid_until && !!daily.report.generated_at
                    Layout.fillWidth: true
                    Layout.maximumWidth: 420
                    implicitHeight: 4
                    radius: 2
                    color: Theme.border
                    readonly property real fraction: {
                        const from = Date.parse(daily.report.generated_at), to = Date.parse(daily.report.valid_until);
                        return to > from ? Math.max(0, Math.min(1, (daily.clock.getTime() - from) / (to - from))) : 0;
                    }
                    Rectangle {
                        width: parent.width * parent.fraction
                        height: parent.height
                        radius: 2
                        color: daily.stale ? Theme.amber : Theme.blue
                    }
                }
                Txt {
                    visible: !!daily.report.valid_until
                    text: qsTranslate("DailyBriefing", "Summary valid until ") + Categories.stamp(daily.report.valid_until)
                    size: 14
                    color: daily.stale ? Theme.amber : Theme.muted
                    Layout.fillWidth: true
                }
                Txt {
                    visible: !!daily.received
                    text: qsTranslate("DailyBriefing", "Received on device ") + Categories.stamp(daily.received)
                    size: 14
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
            DotSync {
                visible: daily.wide && shell.waitingBriefing
                showMark: false
                phase: "waiting"
                Layout.preferredWidth: 164
                Layout.preferredHeight: 108
            }
            DotSignal {
                visible: daily.wide && !shell.waitingBriefing
                Layout.preferredWidth: 164
                Layout.preferredHeight: 126
                count: daily.cards.length
                total: daily.shown.length
                caption: qsTranslate("DailyBriefing", "in summary")
                waiting: shell.waitingBriefing
            }
        }
    }
    MarvinButton {
        visible: !!shell.selectedBriefing && !!daily.history.length && daily.history[0].id !== shell.selectedBriefing
        text: qsTranslate("DailyBriefing", "Open latest edition")
        onClicked: shell.openBriefing()
    }
    GridLayout {
        Layout.fillWidth: true
        columns: daily.wide ? 2 : 1
        columnSpacing: 18
        rowSpacing: 16
        ColumnLayout {
            id: articles
            Layout.row: daily.wide ? 0 : 1
            Layout.column: 0
            opacity: daily.editionOpacity * daily.revealAt(.68,.89)
            transform: Translate { y: 18 * (1 - daily.revealAt(.68,.89)) }
            Layout.fillWidth: true
            Layout.preferredWidth: 780
            Layout.alignment: Qt.AlignTop
            spacing: 12
            Txt {
                text: qsTranslate("DailyBriefing", "Highlights")
                strong: true
                size: 22
            }
            Repeater {
                id: stories
                model: daily.cards
                Rectangle {
                    id: story
                    required property var modelData
                    required property int index
                    readonly property var entry: modelData
                    readonly property color ink: Categories.colors[entry.category] || Theme.blue
                    objectName: "story-" + entry.category
                    readonly property string observation: Categories.observation(entry, daily.clock.getTime())
                    readonly property real until: Categories.deadline(entry)
                    Layout.fillWidth: true
                    implicitHeight: copy.implicitHeight + 36
                    color: Qt.tint(Theme.surface, Qt.rgba(ink.r, ink.g, ink.b, .055))
                    border.color: daily.selectedCategory === entry.category ? ink : Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .18))
                    radius: 10
                    Rectangle {
                        x: 0
                        y: 19
                        width: 3
                        height: Math.min(46, parent.height - 38)
                        color: story.ink
                        radius: 1
                    }
                    ColumnLayout {
                        id: copy
                        anchors {
                            left: parent.left
                            right: parent.right
                            verticalCenter: parent.verticalCenter
                            margins: 20
                        }
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true
                            Glyph {
                                symbol: Categories.icons[story.entry.category]
                                color: story.ink
                            }
                            Txt {
                                text: Categories.labels()[story.entry.category]
                                color: story.ink
                                strong: true
                                Layout.fillWidth: true
                            }
                            Badge {
                                visible: story.entry.severity !== "info"
                                text: Categories.levels()[story.entry.severity] || ""
                                ink: story.entry.severity === "critical" ? Theme.danger : Theme.amber
                            }
                        }
                        Txt {
                            text: story.entry.title
                            strong: true
                            size: story.index === 0 ? 27 : 21
                            Layout.fillWidth: true
                        }
                        Txt {
                            Layout.fillWidth: true
                            size: 18
                            text: story.entry.text
                        }
                        Loader {
                            Layout.fillWidth: true
                            Layout.preferredHeight: item ? item.naturalHeight : 0
                            active: !!story.entry.rich_response?.blocks?.length
                            visible: active
                            sourceComponent: RichBody {
                                rich: story.entry.rich_response || ({})
                                textSize: 18
                                interactive: false
                            }
                        }
                        StatusLabel {
                            Layout.fillWidth: true; glyph: story.observation === "fresh" ? "check-circle" : "clock"
                            ink: story.observation === "fresh" ? Theme.green : Theme.amber
                            label: Categories.observations()[story.observation]
                        }
                        Pair { Layout.fillWidth: true; label: qsTranslate("DailyBriefing", "Source"); value: story.entry.provenance }
                        Pair {
                            Layout.fillWidth: true; label: story.entry.observations?.length ? qsTranslate("DailyBriefing", "Author’s timestamp") : qsTranslate("DailyBriefing", "Observation")
                            value: Categories.stamp(story.entry.observed_at)
                        }
                        Pair { visible: Number.isFinite(story.until); Layout.fillWidth: true; label: qsTranslate("DailyBriefing", "Valid until"); value: Categories.stamp(story.until) }
                        Repeater {
                            model: story.entry.observations || []
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 3
                                readonly property bool expired: modelData.expires != null && daily.clock.getTime() >= modelData.expires * 1000
                                Txt { Layout.fillWidth: true; text: modelData.summary }
                                StatusLabel {
                                    Layout.fillWidth: true; glyph: "clock"; ink: expired ? Theme.amber : Theme.muted
                                    label: modelData.observed == null ? qsTranslate("DailyBriefing", "Measurement time unknown") : Categories.stamp(modelData.observed*1000)
                                }
                                Pair {
                                    visible: modelData.expires != null; Layout.fillWidth: true
                                    label: expired ? qsTranslate("DailyBriefing", "Expired") : qsTranslate("DailyBriefing", "Valid until"); value: Categories.stamp(modelData.expires*1000)
                                }
                            }
                        }
                        Repeater {
                            model: story.entry.links || []
                            AbstractButton {
                                id: source
                                required property var modelData
                                required property int index
                                objectName: "storyLink-" + story.entry.category + "-" + index
                                Layout.fillWidth: true
                                implicitHeight: Math.max(28, contentItem.implicitHeight)
                                Accessible.name: modelData.label
                                hoverEnabled: true
                                contentItem: RowLayout {
                                    spacing: 8
                                    Glyph { symbol: "link"; color: Theme.blue; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                                    Txt {
                                        Layout.fillWidth: true; text: source.modelData.label; color: Theme.blue
                                        font.underline: source.hovered || source.visualFocus
                                    }
                                }
                                onClicked: panel.link(modelData.url)
                            }
                        }
                        MarvinButton {
                            objectName: "backToCategories-" + story.entry.category
                            variant: "link"; glyph: "list-checks"; text: qsTranslate("DailyBriefing", "Categories")
                            onClicked: { categoryGrid.forceActiveFocus(); shell.scrollBriefingTo(daily.wide ? articles : categoryGrid); }
                        }
                    }
                }
            }
            Card {
                id: missing
                visible: daily.selectedCategory !== "" && !daily.cards.some(c => c.category === daily.selectedCategory)
                Layout.fillWidth: true
                Txt { strong: true; size: 22; text: Categories.labels()[daily.selectedCategory] || "" }
                Txt { Layout.fillWidth: true; text: qsTranslate("DailyBriefing", "No observations for this category in this edition.") }
                MarvinButton { text: qsTranslate("DailyBriefing", "Categories"); variant: "link"; onClicked: shell.scrollBriefingTo(daily.wide ? articles : categoryGrid) }
            }
            Card {
                visible: !daily.cards.length
                Layout.fillWidth: true
                Glyph {
                    symbol: shell.waitingBriefing ? "timer" : "book-open"
                    color: Theme.blue
                    implicitWidth: 30
                    implicitHeight: 30
                }
                Txt {
                    text: panel.dotReadFailed ? qsTranslate("DailyBriefing", "No information received") : shell.waitingBriefing ? qsTranslate("DailyBriefing", "Waiting for fresh data") : qsTranslate("DailyBriefing", "Nothing to show yet")
                    strong: true
                    size: 22
                    Layout.fillWidth: true
                }
                Txt {
                    text: shell.waitingBriefing ? qsTranslate("DailyBriefing", "You can open Overview. Late editions will be available in Control Center.") : !daily.shown.length ? qsTranslate("DailyBriefing", "All briefing categories are off.") : qsTranslate("DailyBriefing", "Headlines and observation times will appear when data is available for the selected categories.")
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                DotSync {
                    visible: shell.waitingBriefing && !daily.wide
                    showMark: false
                    phase: "waiting"
                    compact: true
                    Layout.preferredWidth: 80
                    Layout.preferredHeight: 40
                }
            }
            Card {
                visible: !!daily.history.length
                Layout.fillWidth: true
                RowLayout {
                    Glyph {
                        symbol: "clock-counter-clockwise"
                        color: Theme.blue
                    }
                    Txt {
                        text: qsTranslate("DailyBriefing", "Briefing history")
                        size: 19
                        strong: true
                        Layout.fillWidth: true
                    }
                }
                Repeater {
                    model: daily.allHistory ? daily.history : daily.history.slice(0, 3)
                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        title: Categories.stamp(modelData.received)
                        description: daily.report.briefing_id === modelData.id ? qsTranslate("DailyBriefing", "Current edition") : ""
                        MarvinButton {
                            text: qsTranslate("DailyBriefing", "Open")
                            glyph: "caret-right"
                            enabled: daily.report.briefing_id !== modelData.id
                            onClicked: {
                                shell.selectedBriefing = modelData.id;
                                panel.dotAction("read", modelData.id, {});
                            }
                        }
                    }
                }
                MarvinButton {
                    visible: daily.history.length > 3
                    text: daily.allHistory ? qsTranslate("DailyBriefing", "Collapse history") : qsTranslate("DailyBriefing", "All editions (") + daily.history.length + ")"
                    onClicked: daily.allHistory = !daily.allHistory
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            id: categoryGrid
            transform: Translate {
                y: {
                    if (!daily.wide || shell.dotPassage.moving || categoryGrid.height + 36 >= shell.briefingScroll.height)
                        return 0;
                    const offset = shell.briefingScroll.contentY;
                    const top = categoryGrid.parent.mapToItem(shell.briefingScroll.contentItem, 0, categoryGrid.y).y;
                    return Math.max(0, Math.min(articles.height + shell.briefingTail - categoryGrid.height, offset - top + 18));
                }
            }
            Layout.row: 0
            Layout.column: daily.wide ? 1 : 0
            Layout.preferredWidth: 545
            Layout.alignment: Qt.AlignTop
            Layout.maximumHeight: implicitHeight
            spacing: 12
            Txt {
                text: qsTranslate("DailyBriefing", "Categories", "alternative 1")
                size: 22
                strong: true
            }
            GridLayout {
                Layout.fillWidth: true
                columns: width >= 345 ? 2 : 1
                columnSpacing: 10
                rowSpacing: 10
                uniformCellWidths: true
                Layout.maximumHeight: implicitHeight
                Repeater {
                    model: daily.shown
                    DotSourceTile {
                        id: sourceTile
                        required property string modelData
                        Layout.fillWidth: true

                        required property int index
                        opacity: daily.revealAt(.71 + Math.min(index,6) * .022,.85 + Math.min(index,6) * .022)
                        transform: Translate { y: 16 * (1 - sourceTile.opacity) }
                        category: modelData
                        entry: daily.cards.find(c => c.category === modelData) || null
                        selected: daily.selectedCategory === category
                        onActivated: daily.selectCategory(modelData)
                        clock: daily.clock
                    }
                }
            }
            Txt {
                visible: !daily.shown.length
                text: qsTranslate("DailyBriefing", "No categories selected")
                color: Theme.muted
            }
            MarvinButton {
                text: qsTranslate("DailyBriefing", "Monitoring")
                glyph: "pulse"
                onClicked: shell.go("modules", "dot")
            }
        }
    }
}
