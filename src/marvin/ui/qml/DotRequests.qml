import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property bool isolated: snapshot.state === "pr_testing"
    readonly property var requests: snapshot.requests || []
    property var cursors: []
    property var olderPage: null
    readonly property var last: requests[0] || ({})
    readonly property string nextCursor: olderPage ? olderPage.next : snapshot.requests_next || ""
    Connections {
        target: panel
        function onDotHistoryLoaded(before, data) {
            if (before === page.cursors[page.cursors.length-1]) page.olderPage = data;
        }
    }
    function previousPage() {
        cursors = cursors.slice(0, -1);
        if (cursors.length) panel.dotHistory(cursors[cursors.length-1]);
        else olderPage = null;
    }
    readonly property var names: ({
            pending: qsTranslate("DotRequests", "Sending"),
            sent: qsTranslate("DotRequests", "Awaiting response"),
            running: qsTranslate("DotRequests", "Recipient processing request"),
            answered: qsTranslate("DotRequests", "Response received"),
            failed: qsTranslate("DotRequests", "Delivery failed"),
            interrupted: qsTranslate("DotRequests", "Interrupted by restart"),
            cancelled: qsTranslate("DotRequests", "Request cancelled"),
            lease_expired: qsTranslate("DotRequests", "Recipient registration expired"),
            revoked: qsTranslate("DotRequests", "Request cancelled after access revocation"),
            module_disabled: qsTranslate("DotRequests", "Request stopped with Dot"),
            recipient_changed: qsTranslate("DotRequests", "Request ended on recipient change"),
            expired: qsTranslate("DotRequests", "Request timed out")
        })
    readonly property bool failure: ["failed", "interrupted", "expired", "revoked", "module_disabled", "recipient_changed","lease_expired"].includes(last.state)
    readonly property int stage: last.state === "answered" ? 3 : ["sent","running"].includes(last.state) ? 2 : last.state === "pending" ? 1 : 0
    readonly property int failedStage: last.state === "failed" ? 1 : last.state === "expired" ? 2 : -1
    spacing: 16
    DotHeader {
        Layout.fillWidth: true
        icon: "chat-text"
        kicker: qsTranslate("DotRequests", "Request from device")
        title: page.isolated ? qsTranslate("DotRequests", "Manual requests paused") : page.names[page.last.state] || (page.snapshot.pending_url ? qsTranslate("DotRequests", "Confirm recipient") : page.snapshot.subscribed ? qsTranslate("DotRequests", "Ready to send") : qsTranslate("DotRequests", "No subscription"))
        detail: page.isolated ? Categories.isolated() + qsTranslate("DotRequests", ". History is available.") : page.failure ? (page.last.state === "expired" ? qsTranslate("DotRequests", "No matching response arrived in time. Send a new request if needed.") : qsTranslate("DotRequests", "Check subscription and recipient availability before sending again.")) : page.last.state === "running" ? qsTranslate("DotRequests", "Recipient confirmed work on this request.") : page.last.state === "sent" ? qsTranslate("DotRequests", "Recipient accepted the event. The response will appear in this device’s history.") : page.last.state === "answered" ? qsTranslate("DotRequests", "Response saved with original question.") : page.snapshot.subscribed ? qsTranslate("DotRequests", "Enter a question and send it to Dot.") : qsTranslate("DotRequests", "Connect a background recipient and confirm its address on this device.")
        ink: page.isolated ? Theme.muted : page.failure ? Theme.danger : page.last.state === "answered" ? Theme.green : Theme.blue
        DotSync {
            visible: page.controller.wide
            phase: page.last.state || "idle"
            Layout.preferredWidth: 94
            Layout.preferredHeight: 72
        }
        ColumnLayout {
            spacing: 8
            RowLayout {
                spacing: 4
                Repeater {
                    model: ["chat-text", "plugs-connected", "check-circle"]
                    RowLayout {
                        required property int index
                        required property string modelData
                        spacing: 4
                        Rectangle {
                            visible: index > 0
                            implicitWidth: 18
                            implicitHeight: 1
                            color: index < page.stage ? Theme.blue : Theme.border
                        }
                        Rectangle {
                            id: stepNode
                            implicitWidth: 34
                            implicitHeight: 34
                            radius: 17
                            color: index < page.stage ? Theme.selected : Theme.surface
                            border.color: index === page.failedStage ? Theme.danger : index < page.stage ? Theme.blue : Theme.border
                            SequentialAnimation on opacity {
                                running: ["pending", "sent", "running"].includes(page.last.state) && index === page.stage && Theme.motion(page, true) > 0
                                loops: Animation.Infinite
                                NumberAnimation {
                                    from: .45
                                    to: 1
                                    duration: 650
                                }
                                NumberAnimation {
                                    from: 1
                                    to: .45
                                    duration: 650
                                }
                                onRunningChanged: if (!running)
                                    stepNode.opacity = 1
                            }
                            Glyph {
                                anchors.centerIn: parent
                                symbol: index === page.failedStage ? "warning" : modelData
                                color: index === page.failedStage ? Theme.danger : index < page.stage ? Theme.blue : Theme.muted
                                width: 17
                                height: 17
                            }
                        }
                    }
                }
            }
            Txt {
                text: qsTranslate("DotRequests", "Request  →  Delivery  →  Response")
                color: Theme.muted
                size: 13
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: page.controller.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 550
            Layout.alignment: Qt.AlignTop
            Txt {
                text: qsTranslate("DotRequests", "Recipient")
                strong: true
                size: 20
            }
            RowLayout {
                Glyph {
                    symbol: page.snapshot.subscribed ? "link" : "link-break"
                    color: page.snapshot.subscribed ? Theme.blue : Theme.muted
                }
                Txt {
                    Layout.fillWidth: true
                    text: page.isolated ? qsTranslate("DotRequests", "Production recipient isolated") : page.snapshot.subscribed ? page.snapshot.receiver_host : qsTranslate("DotRequests", "No active subscription")
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                visible: !!page.snapshot.pending_url
                Txt {
                    text: Categories.approvalText(page.snapshot)
                    strong: true
                    color: Theme.amber
                    Layout.fillWidth: true
                }
                Txt {
                    text: page.snapshot.pending_url || ""
                    Layout.fillWidth: true
                }
                EventApprovalButton {
                    buttonName: "approveManualReceiver"
                    text: qsTranslate("DotRequests", "Allow this address")
                    glyph: "shield-check"
                    approvalAction: "approve_callback"; lease: page.snapshot
                }
            }
            MarvinButton {
                visible: !!page.snapshot.approved || !!page.snapshot.pending_url
                text: qsTranslate("DotRequests", "Revoke request consent")
                onClicked: panel.dotAction("forget_callback", "", {})
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 1
                color: Theme.border
            }
            StatusLabel {
                Layout.fillWidth: true; glyph: page.snapshot.subscribed ? "check-circle" : "plug"
                ink: Theme.stateInk(page.snapshot.state); label: Categories.subscriptionStates()[page.snapshot.state] || qsTranslate("DotRequests", "New request")
            }
            Entry {
                id: question
                enabled: !page.isolated
                objectName: "dotQuestion"
                text: page.controller.draft
                onTextEdited: page.controller.draft = text
                Layout.fillWidth: true
                maximumLength: 500
                Accessible.name: qsTranslate("DotRequests", "Request text")
                placeholderText: qsTranslate("DotRequests", "What would you like to send?")
            }
            MarvinButton {
                text: panel.dotSending ? qsTranslate("DotRequests", "Sending request…") : qsTranslate("DotRequests", "Send request")
                glyph: "caret-right"
                variant: "primary"
                enabled: !!page.snapshot.subscribed && !!question.text.trim() && !panel.dotSending
                onClicked: panel.dotAction("request", question.text, {})
            }
            SettingRow {
                Layout.fillWidth: true
                title: qsTranslate("DotRequests", "Show replies over other windows")
                description: qsTranslate("DotRequests", "Replies are also saved in History. You can switch apps.")
                Switcher {
                    objectName: "dotAutoShowAnswers"
                    label: qsTranslate("DotRequests", "Show Dot replies automatically")
                    checked: page.snapshot.preferences?.auto_show_answers ?? true
                    onClicked: page.controller.save("auto_show_answers", !(page.snapshot.preferences?.auto_show_answers ?? true))
                }
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 780
            Layout.alignment: Qt.AlignTop
            RowLayout {
                Glyph {
                    symbol: "clock-counter-clockwise"
                    color: Theme.blue
                }
                Txt {
                    text: qsTranslate("DotRequests", "Request history")
                    strong: true
                    size: 20
                    Layout.fillWidth: true
                }
            }
            Txt {
                visible: !page.requests.length
                text: qsTranslate("DotRequests", "No requests sent yet.")
                color: Theme.muted
                Layout.fillWidth: true
            }
            Repeater {
                model: page.olderPage?.items || page.requests
                ColumnLayout {
                    id: thread
                    required property var modelData
                    readonly property bool bad: ["failed", "expired", "interrupted", "revoked", "module_disabled", "recipient_changed","lease_expired"].includes(modelData.state)
                    readonly property color ink: bad ? Theme.danger : modelData.state === "answered" ? Theme.green : Theme.blue
                    Layout.fillWidth: true
                    spacing: 8
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: 1
                        color: Theme.border
                    }
                    RowLayout {
                        Glyph {
                            symbol: thread.bad ? "warning" : thread.modelData.state === "answered" ? "check-circle" : "clock"
                            color: thread.ink
                        }
                        Txt {
                            text: page.names[thread.modelData.state] || qsTranslate("DotRequests", "Unknown status")
                            strong: true
                            color: thread.ink
                            Layout.fillWidth: true
                        }
                    }
                    Txt {
                        text: modelData.question || qsTranslate("DotRequests", "Dot request")
                        strong: true
                        size: 18
                        Layout.fillWidth: true
                    }
                    Txt {
                        visible: !!text
                        text: modelData.answer || (modelData.has_rich ? qsTranslate("DotRequests", "Structured response") : "")
                        Layout.fillWidth: true
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: qsTranslate("DotRequests", "Delivery progress")
                        Repeater {
                            model: [[qsTranslate("DotRequests", "Created"),"created"],[qsTranslate("DotRequests", "First delivery attempt"),"first_attempt_at"],[qsTranslate("DotRequests", "Webhook confirmed delivery"),"delivered_at"],[qsTranslate("DotRequests", "Accepted"),"started_at"],[qsTranslate("DotRequests", "Response received"),"answered_at"]]
                            Pair {
                                required property var modelData
                                Layout.fillWidth: true; label: modelData[0]
                                readonly property var stamp: thread.modelData[modelData[1]]
                                value: stamp == null ? qsTranslate("DotRequests", "No timestamp") : Categories.stamp(stamp*1000)
                            }
                        }
                        Repeater {
                            model: [[qsTranslate("DotRequests", "Processing"),thread.modelData.processing_seconds],[qsTranslate("DotRequests", "Response time"),thread.modelData.elapsed_seconds]].filter(v => v[1] != null)
                            Pair {
                                required property var modelData
                                Layout.fillWidth: true; label: modelData[0]; value: panel.formatNumber(Math.round(modelData[1]*10)/10,8) + qsTranslate("DotRequests", " s")
                            }
                        }
                        Pair {
                            Layout.fillWidth: true; visible: thread.modelData.state === "answered"
                            label: qsTranslate("DotRequests", "Response display")
                            value: ({displayed:qsTranslate("DotRequests", "Display confirmed"), dismissed:qsTranslate("DotRequests", "Window closed after display"), stored:qsTranslate("DotRequests", "Saved in History"),
                                     queued:qsTranslate("DotRequests", "Queued for display"), expired:qsTranslate("DotRequests", "Display expired")})[thread.modelData.presentation_receipt] || qsTranslate("DotRequests", "Display not confirmed")
                        }
                        Pair { Layout.fillWidth: true; label: qsTranslate("DotRequests", "ID"); value: thread.modelData.id }
                    }
                    MarvinButton {
                        visible: ["answered","failed","interrupted","expired","revoked","module_disabled","recipient_changed","lease_expired"].includes(thread.modelData.state) && !!thread.modelData.in_history
                        text: qsTranslate("DotRequests", "Open in response history"); variant: "link"; glyph: "book-open"
                        onClicked: panel.messageDetails("dot:" + thread.modelData.id)
                    }
                    MarvinButton {
                        visible: ["pending", "sent", "running"].includes(modelData.state)
                        text: qsTranslate("DotRequests", "Cancel")
                        onClicked: panel.dotAction("cancel", modelData.id, {})
                    }
                }
            }
            RowLayout {
                visible: !!page.nextCursor || !!page.cursors.length
                MarvinButton { text: qsTranslate("DotRequests", "Newer"); enabled: !!page.cursors.length; onClicked: page.previousPage() }
                MarvinButton {
                    text: qsTranslate("DotRequests", "Earlier"); enabled: !!page.nextCursor
                    onClicked: {
                        if (page.cursors[page.cursors.length-1] !== page.nextCursor)
                            page.cursors = page.cursors.concat([page.nextCursor]);
                        panel.dotHistory(page.nextCursor);
                    }
                }
            }
        }
    }
    Card {
        Layout.fillWidth: true
        property bool expanded: false
        id: registration
        RowLayout {
            Layout.fillWidth: true
            Glyph { symbol: "plugs-connected"; color: Theme.blue }
            Txt { text: qsTranslate("DotRequests", "Subscription registration"); size: 20; strong: true; Layout.fillWidth: true }
            MarvinButton {
                text: registration.expanded ? qsTranslate("DotRequests", "Collapse") : qsTranslate("DotRequests", "Route and client")
                variant: "link"; onClicked: registration.expanded = !registration.expanded
            }
        }
        Pair {
            Layout.fillWidth: true; visible: registration.expanded; label: qsTranslate("DotRequests", "Callback connection")
            value: ({direct:qsTranslate("DotRequests", "Direct"), http:qsTranslate("DotRequests", "HTTP proxy"), socks5:qsTranslate("DotRequests", "SOCKS5 proxy")})[page.snapshot.callback_route] || qsTranslate("DotRequests", "Route unknown")
        }
        Pair { Layout.fillWidth: true; visible: registration.expanded && !!page.snapshot.tunnel_version; label: qsTranslate("DotRequests", "Client version"); value: page.snapshot.tunnel_version || "—" }
        EventConnectionDetails { Layout.fillWidth: true; lease: page.snapshot }
    }
}
