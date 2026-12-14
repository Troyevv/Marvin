import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    required property bool accessPage
    readonly property var prefs: controller.p
    readonly property string key: accessPage ? "allowed" : "categories"
    readonly property var chosen: prefs[key] || []
    readonly property var catalog: Object.keys(Categories.labels())
    readonly property var modes: ["daily", "always", "new"]
    readonly property var frequencies: [qsTranslate("DotPolicy", "Once a day"), qsTranslate("DotPolicy", "Every full launch"), qsTranslate("DotPolicy", "New briefing only")]
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        kicker: page.accessPage ? qsTranslate("DotPolicy", "Data access") : qsTranslate("DotPolicy", "When opening Control Center")
        icon: page.accessPage ? "shield-check" : "book-open"
        title: page.accessPage ? (page.chosen.length ? qsTranslate("DotPolicy", "Selective sharing") : qsTranslate("DotPolicy", "Category sharing blocked")) : !page.prefs.briefing ? qsTranslate("DotPolicy", "Briefing off") : page.frequencies[page.modes.indexOf(page.prefs.frequency)] || qsTranslate("DotPolicy", "Frequency unset")
        detail: page.accessPage ? qsTranslate("DotPolicy", "Gateway clients receive only allowed categories with active permission.") : qsTranslate("DotPolicy", "After startup, Control Center opens the summary according to your rule.")
        DotSignal {
            total: page.catalog.length
            count: page.chosen.length
            caption: page.accessPage ? qsTranslate("DotPolicy", "allowed") : qsTranslate("DotPolicy", "selected")
            Layout.preferredWidth: 160
            Layout.preferredHeight: 110
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            Txt {
                text: page.accessPage ? qsTranslate("DotPolicy", "Allowed categories") : qsTranslate("DotPolicy", "Summary categories")
                strong: true
                size: 21
                Layout.fillWidth: true
            }
            Repeater {
                model: page.catalog
                ColumnLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Glyph {
                            symbol: Categories.icons[modelData]
                            color: page.chosen.includes(modelData) ? Theme.blue : Theme.muted
                        }
                        Txt {
                            text: Categories.labels()[modelData]
                            strong: page.chosen.includes(modelData)
                            Layout.fillWidth: true
                        }
                        Switcher {
                            objectName: "dotCategory-" + modelData
                            label: Categories.labels()[modelData]
                            checked: page.chosen.includes(modelData)
                            onClicked: page.controller.save(page.key, page.chosen.includes(modelData) ? page.chosen.filter(c => c !== modelData) : page.chosen.concat([modelData]))
                        }
                    }
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 660
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: page.accessPage ? "key" : "gear-six"
                    color: Theme.blue
                }
                Txt {
                    text: page.accessPage ? qsTranslate("DotPolicy", "Gateway permissions") : qsTranslate("DotPolicy", "Show briefing")
                    strong: true
                    size: 21
                    Layout.fillWidth: true
                }
            }
            Txt {
                Layout.fillWidth: true
                visible: page.accessPage
                text: qsTranslate("DotPolicy", "All MCP clients share this policy. You approve each test image separately.")
                color: Theme.muted
            }
            Pair {
                visible: page.accessPage; Layout.fillWidth: true; label: qsTranslate("DotPolicy", "Read settings via Gateway")
                value: panel.dot.gateway_read_available === true ? qsTranslate("DotPolicy", "Local access allowed") : panel.dot.gateway_read_available === false ? qsTranslate("DotPolicy", "Access blocked") : qsTranslate("DotPolicy", "No information")
            }
            Repeater {
                model: page.accessPage ? ["dot_read", "dot_briefing_read", "dot_publish", "dot_notify", "dot_events", "dot_image"] : []
                GrantRow {
                    required property string modelData
                    grantName: modelData
                    Layout.fillWidth: true
                }
            }
            SettingRow {
                visible: !page.accessPage
                Layout.fillWidth: true
                title: qsTranslate("DotPolicy", "Briefing on open")
                Switcher {
                    label: qsTranslate("DotPolicy", "Show briefing")
                    checked: !!page.prefs.briefing
                    onClicked: page.controller.save("briefing", !page.prefs.briefing)
                }
            }
            SettingRow {
                visible: !page.accessPage && !!page.prefs.briefing
                Layout.fillWidth: true
                title: qsTranslate("DotPolicy", "Frequency")
                Choice {
                    model: page.frequencies
                    currentIndex: page.modes.indexOf(page.prefs.frequency)
                    onActivated: index => page.controller.save("frequency", page.modes[index])
                }
            }
            Disclosure {
                visible: !page.accessPage; Layout.fillWidth: true; title: qsTranslate("DotPolicy", "Wait and delivery settings")
                SettingRow {
                    visible: !!page.prefs.briefing
                    Layout.fillWidth: true
                    title: qsTranslate("DotPolicy", "Startup wait, s")
                    DotNumber {
                        label: qsTranslate("DotPolicy", "Publication wait in seconds")
                        from: 0
                        to: 15
                        value: page.prefs.wait_seconds ?? 3
                        onValueModified: page.controller.save("wait_seconds", value)
                    }
                }
                SettingRow {
                    visible: !page.accessPage; Layout.fillWidth: true
                    title: qsTranslate("DotPolicy", "Briefing request lifetime, s")
                    DotNumber { label: qsTranslate("DotPolicy", "Request lifetime"); from: 30; to: 900; value: page.prefs.generation_timeout ?? 180
                        onValueModified: page.controller.save("generation_timeout", value) }
                }
                SettingRow {
                    visible: !page.accessPage; Layout.fillWidth: true
                    title: qsTranslate("DotPolicy", "Delivery retries")
                    DotNumber { label: qsTranslate("DotPolicy", "Retries"); from: 0; to: 2; value: page.prefs.generation_retries ?? 2
                        onValueModified: page.controller.save("generation_retries", value) }
                }
            }
            SectionTitle { visible: !page.accessPage; Layout.fillWidth: true; title: qsTranslate("DotPolicy", "Briefing delivery"); glyph: "book-open" }
            StatusLabel {
                visible: !page.accessPage; Layout.fillWidth: true; glyph: panel.dot.briefing_subscription?.subscribed ? "check-circle" : "plug"
                label: Categories.subscriptionStates()[panel.dot.briefing_subscription?.state] || qsTranslate("DotPolicy", "No information")
                ink: Theme.stateInk(panel.dot.briefing_subscription?.state)
            }
            Txt {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.pending_url; Layout.fillWidth: true
                text: Categories.approvalText(panel.dot.briefing_subscription); color: Theme.amber
            }
            Pair {
                visible: !page.accessPage && (!!panel.dot.briefing_subscription?.pending_url || !!panel.dot.briefing_subscription?.subscribed)
                Layout.fillWidth: true; label: qsTranslate("DotPolicy", "Recipient")
                value: panel.dot.briefing_subscription?.pending_url || panel.dot.briefing_subscription?.receiver_host || "—"
            }
            EventConnectionDetails { visible: !page.accessPage; Layout.fillWidth: true; lease: panel.dot.briefing_subscription }
            Pair { visible: !page.accessPage && !!panel.dot.generation?.state; Layout.fillWidth: true; label: qsTranslate("DotPolicy", "Last request"); value: Theme.status(panel.dot.generation?.state) }
            Disclosure {
                visible: !page.accessPage && !!panel.dot.generation?.id; Layout.fillWidth: true
                title: qsTranslate("DotPolicy", "Last briefing request progress")
                Repeater {
                    model: [[qsTranslate("DotPolicy", "Request created"), "created"], [qsTranslate("DotPolicy", "First delivery attempt"), "first_attempt_at"],
                            [qsTranslate("DotPolicy", "Webhook confirmed delivery"), "delivered_at"], [qsTranslate("DotPolicy", "Dot started work"), "started_at"],
                            [qsTranslate("DotPolicy", "Edition received"), "published_at"], [qsTranslate("DotPolicy", "Edition shown"), "displayed_at"]]
                    Pair {
                        required property var modelData
                        Layout.fillWidth: true; label: modelData[0]
                        readonly property var stamp: panel.dot.generation?.[modelData[1]]
                        value: stamp ? Categories.stamp(typeof stamp === "string" ? Date.parse(stamp) : stamp*1000) : qsTranslate("DotPolicy", "No timestamp")
                    }
                }
            }
            EventApprovalButton {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.pending_url
                text: qsTranslate("DotPolicy", "Allow briefing requests"); glyph: "shield-check"
                approvalAction: "approve_briefing"; lease: panel.dot.briefing_subscription
            }
            MarvinButton {
                visible: !page.accessPage && !!panel.dot.briefing_subscription?.approved
                text: qsTranslate("DotPolicy", "Revoke briefing subscription")
                onClicked: panel.dotAction("forget_briefing", "", {})
            }
            MarvinButton {
                visible: !page.accessPage
                text: qsTranslate("DotPolicy", "Open briefing")
                glyph: "book-open"
                onClicked: shell.openBriefing()
            }
        }
    }
}
