import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Controls.Basic

Window {
    id: dialog
    objectName: "decisionWindow"
    transientParent: null
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint
    property var d: panel.decision
    readonly property string kind: d.kind || ""
    readonly property var plan: d.plan || ({})
    readonly property bool operation: kind === "plan" || kind === "result"
    readonly property var steps: plan.steps || []
    readonly property bool rollback: !!plan.rollback_of
    readonly property string hive: plan.elevation ? "HKLM" : "HKCU"
    readonly property string heading: ({
                                           plan: qsTranslate("DecisionWindow", "Confirm operation"),
                                           capture: d.archive ? qsTranslate("DecisionWindow", "Archive notebook entry?") : qsTranslate("DecisionWindow", "Allow data transfer?"),
                                           result: ["approved", "running"].includes(d.state) ? qsTranslate("DecisionWindow", "Running operation") :
                                                                                               qsTranslate("DecisionWindow", "Operation result"),
                                           message: qsTranslate("DecisionWindow", "ChatGPT response"),
                                           job: qsTranslate("DecisionWindow", "Task details")
                                       })[kind] || "Marvin"
    title: Theme.profile.toUpperCase() + " · " + heading
    color: Theme.surface
    visible: false
    readonly property int fitWidth: operation && steps.length > 1 ? 724 : kind === "capture" ? 582 : 650
    readonly property int naturalHeight: Math.ceil(contents.implicitHeight + header.implicitHeight +
                                                  actions.implicitHeight + 2 + sheet.spacing * 4 + 44)
    width: 650
    height: 400
    property size lastAuto: Qt.size(0,0)
    property bool fitting: false
    property bool manualHeight: false
    property bool manualWidth: false
    function fitContent() {
        if (!visible || fitting) return;
        fitting = true;
        panel.fitDecision(manualWidth ? width : fitWidth, manualHeight ? height : naturalHeight);
        lastAuto = Qt.size(width,height);
        fitting = false;
    }
    onFitWidthChanged: Qt.callLater(fitContent)
    onNaturalHeightChanged: Qt.callLater(fitContent)
    onWidthChanged: if (visible && !fitting && lastAuto.width && width !== lastAuto.width) manualWidth = true
    onHeightChanged: if (visible && !fitting && lastAuto.height && height !== lastAuto.height) manualHeight = true
    minimumWidth: Math.min(360, Screen.desktopAvailableWidth)
    minimumHeight: 220
    function val(v) {
        return v == null ? qsTranslate("DecisionWindow", "missing") : String(v);
    }
    function path(s) {
        return hive + "\\Software\\MarvinR13Probe" + s.slot;
    }
    readonly property string consentKey: kind === "plan" ? d.digest : kind === "capture" ? d.requestId : ""
    onConsentKeyChanged: {
        scroll.contentY = 0;
        deny.forceActiveFocus();
    }
    function dismiss() {
        if (consentKey || !panel.preferences.animations) { panel.closeDialog(); return; }
        if (!dismissal.running) dismissal.start();
    }
    onDChanged: { dismissal.stop(); sheet.opacity = 1; }
    function animateVisibility() {
        if (visible && panel.preferences.animations) entrance.restart();
        else { entrance.stop(); dismissal.stop(); sheet.opacity=1; }
    }
    NumberAnimation { id: entrance; target: sheet; property: "opacity"; from: 0.86; to: 1; duration: Theme.transition; easing.type: Theme.easing }
    NumberAnimation { id: dismissal; target: sheet; property: "opacity"; to: 0.55; duration: Theme.micro; easing.type: Theme.easing; onFinished: panel.closeDialog() }
    onClosing: function (event) {
        event.accepted = false;
        dismiss();
    }
    Shortcut {
        sequence: "Escape"
        enabled: dialog.visible
        onActivated: dialog.dismiss()
    }
    ColumnLayout {
        id: sheet
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14
        RowLayout {
            id: header
            Layout.fillWidth: true
            Glyph {
                visible: dialog.d.recipient === "codex" || dialog.d.jobKind === "codex" || dialog.d.module === "codex"
                symbol: "codex-branch"; color: Theme.moduleStyle("codex").ink
                Layout.preferredWidth: 32; Layout.preferredHeight: 32
            }
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: dialog.heading
                    size: 22
                    strong: true
                    Layout.fillWidth: true
                }
                Txt {
                    text: dialog.operation ? qsTranslate("DecisionWindow", "System · local decision") : dialog.kind === "capture"
                                             ? (dialog.d.archive ? qsTranslate("DecisionWindow", "EDGPT · personal notebook") : dialog.d.file ? qsTranslate("DecisionWindow", "One-time request · System") : qsTranslate("DecisionWindow", "One-time request · Desktop")) : qsTranslate("DecisionWindow", "Local history")
                    color: Theme.muted
                }
            }
            MarvinButton {
                glyph: "x"
                hint: qsTranslate("DecisionWindow", "Close")
                variant: "ghost"
                onClicked: dialog.dismiss()
            }
        }
        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }
        Flickable {
            id: scroll
            objectName: "decisionScroll"
            clip: true
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: width
            contentHeight: contents.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: MarvinScrollBar {}
            ColumnLayout {
                id: contents
                width: scroll.width - 8
                spacing: 14
                Fact {
                    visible: !!dialog.d.archive
                    Layout.fillWidth: true
                    label: qsTranslate("DecisionWindow", "Entry · ") + (dialog.d.archive?.entry_id || "") + qsTranslate("DecisionWindow", " · revision ") + (dialog.d.archive?.revision || "")
                    value: dialog.d.archive?.title || ""
                    glyph: "archive"
                }
                Loader {
                    active: dialog.operation && dialog.plan.action === "application_lifecycle"
                    visible: active
                    Layout.fillWidth: true
                    sourceComponent: LifecycleDecision { operation: dialog.d }
                }
                Loader {
                    active: dialog.operation && dialog.plan.action === "windows_command"
                    visible: active
                    Layout.fillWidth: true
                    sourceComponent: CommandDecision { operation: dialog.d }
                }
                OperationView {
                    visible: dialog.operation && !["file_changes", "application_lifecycle", "windows_command"].includes(dialog.plan.action)
                    operation: visible ? dialog.d : ({})
                    Layout.fillWidth: true
                }
                ColumnLayout {
                    visible: dialog.operation && dialog.plan.action === "file_changes"
                    Layout.fillWidth: true
                    Fact { Layout.fillWidth:true; label:qsTranslate("DecisionWindow", "File location"); value:dialog.plan.scope || ""; glyph:"folder"; ink:Theme.blue }
                    Txt { Layout.fillWidth:true; strong:true; text:dialog.plan.risk === "irreversible_files" ? qsTranslate("DecisionWindow", "Plan includes permanent deletion") : qsTranslate("DecisionWindow", "File operation") }
                    Repeater {
                        model: dialog.operation && dialog.plan.action === "file_changes" ? dialog.steps : []
                        Card {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            Txt { Layout.fillWidth:true;strong:true;text:({"cleanup_batch":qsTranslate("DecisionWindow", "Permanently delete listed items"),"create_text":qsTranslate("DecisionWindow", "Create text"),"replace_text":qsTranslate("DecisionWindow", "Replace text"),"create_directory":qsTranslate("DecisionWindow", "Create folder"),"remove_empty_directory":qsTranslate("DecisionWindow", "Delete empty folder"),"copy":qsTranslate("DecisionWindow", "Copy"),"move":qsTranslate("DecisionWindow", "Move"),"recycle":qsTranslate("DecisionWindow", "Move to Recycle Bin"),"delete":qsTranslate("DecisionWindow", "Delete permanently"),"empty_recycle":qsTranslate("DecisionWindow", "Delete from Recycle Bin")})[modelData.method] || "" }
                            Txt { Layout.fillWidth:true;text:modelData.path + (modelData.destination ? " → " + modelData.destination : "") }
                            Txt { Layout.fillWidth:true;text:modelData.bytes + qsTranslate("DecisionWindow", " bytes") + (modelData.before ? qsTranslate("DecisionWindow", " · original size ") + modelData.before.size : "") }
                            Disclosure {
                                Layout.fillWidth:true; visible: dialog.kind === "plan" && !!modelData.content_hash
                                title:qsTranslate("DecisionWindow", "Contents after writing")
                                Txt { Layout.fillWidth:true; text:(dialog.d.file_preview || [])[index] || "" }
                            }
                            Txt { Layout.fillWidth:true;visible:!!modelData.content_hash;text:"SHA-256: " + (modelData.content_hash || "") }
                            readonly property var receipt: (dialog.d.file_results || [])[index] || ({})
                            Txt {
                                Layout.fillWidth:true; visible:dialog.kind === "result"
                                text: ({"applied":qsTranslate("DecisionWindow", "Complete"), "pending":qsTranslate("DecisionWindow", "Pending"), "intent":qsTranslate("DecisionWindow", "Review required"), "error":qsTranslate("DecisionWindow", "Error"), "skipped":qsTranslate("DecisionWindow", "Skipped")})[receipt.outcome] || receipt.outcome || ""
                            }
                            Txt { Layout.fillWidth:true;visible:!!receipt.reason;text:receipt.reason || "" }
                            Txt {
                                Layout.fillWidth:true;visible:receipt.measured_free_delta != null
                                text:qsTranslate("DecisionWindow", "Estimated data deleted: ") + receipt.estimated_removed_bytes + qsTranslate("DecisionWindow", " B · free space change: ") + receipt.measured_free_delta + qsTranslate("DecisionWindow", " B")
                            }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: !!dialog.d.cleanup_targets
                        readonly property var page: dialog.d.cleanup_targets || ({})
                        Txt { Layout.fillWidth:true; strong:true; text:qsTranslate("DecisionWindow", "Cleanup targets: ") + (parent.page.total || 0) }
                        Txt { Layout.fillWidth:true; text:"SHA-256: " + (parent.page.manifest_hash || ""); wrapMode: Text.WrapAnywhere }
                        Repeater {
                            model: dialog.d.cleanup_targets?.items || []
                            Txt { required property var modelData; Layout.fillWidth:true
                                text: (modelData.ordinal+1) + ". " + modelData.path + " · " + modelData.bytes + qsTranslate("DecisionWindow", " B · ") + modelData.provider + (modelData.reason ? " · " + modelData.reason : "") }
                        }
                        RowLayout {
                            MarvinButton { text:qsTranslate("DecisionWindow", "Back"); enabled: (dialog.d.cleanup_offset || 0)>0; onClicked:panel.cleanupPage(Math.max(0,dialog.d.cleanup_offset-20)) }
                            MarvinButton { text:qsTranslate("DecisionWindow", "Next"); enabled:dialog.d.cleanup_targets?.next_offset != null; onClicked:panel.cleanupPage(dialog.d.cleanup_targets.next_offset) }
                        }
                    }
                    Txt { Layout.fillWidth:true;text:dialog.plan.reversible ? qsTranslate("DecisionWindow", "Restoring requires new approval and file verification.") : qsTranslate("DecisionWindow", "Full plan rollback unavailable.") }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !!dialog.d.file
                    Layout.fillWidth: true
                    Fact { Layout.fillWidth:true;label:qsTranslate("DecisionWindow", "Share file contents");value:dialog.d.file || "";glyph:"shield-check";ink:Theme.amber }
                    Txt { Layout.fillWidth:true;text:qsTranslate("DecisionWindow", "Offset + maximum bytes: ") + (dialog.d.byte_range || "") }
                    Txt { Layout.fillWidth:true;text:dialog.d.recipient || "" }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !!dialog.d.target
                    Layout.fillWidth: true
                    spacing: 15
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        Tile { glyph:"desktop-focus";ink:Theme.moduleStyle("desktop").ink;implicitWidth:54;implicitHeight:54 }
                        ColumnLayout {
                            Layout.fillWidth:true
                            Txt { text:qsTranslate("DecisionWindow", "Capture target");color:Theme.muted;size:13 }
                            Txt { Layout.fillWidth:true;text:dialog.d.target || "";strong:true;size:21 }
                            Txt { Layout.fillWidth:true;text:dialog.d.geometry || "";color:Theme.muted }
                        }
                    }
                    Rectangle { Layout.fillWidth:true;height:1;color:Theme.border }
                    Fact { Layout.fillWidth:true;label:qsTranslate("DecisionWindow", "Recipient of one PNG");value:dialog.d.recipient || "";glyph:"shield-check";ink:Theme.amber }
                    Txt { Layout.fillWidth:true;text:qsTranslate("DecisionWindow", "Visible text is included. The next transfer requires new approval.");color:Theme.muted }
                    Disclosure {
                        Layout.fillWidth:true; title:qsTranslate("DecisionWindow", "Request ID")
                        Txt { Layout.fillWidth:true;text:dialog.d.requestId || "";size:13;color:Theme.muted }
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !dialog.d.target && !dialog.d.file && !dialog.d.archive
                    Layout.fillWidth: true
                    spacing: 13
                    Notice {
                        Layout.fillWidth: true
                        message: dialog.d.recipient === "codex" ? qsTranslate("DecisionWindow", "Allow one screenshot of the test window to be sent as a PNG to the external OpenAI Codex model to read the code?") : dialog.d.target ? qsTranslate("DecisionWindow", "Share one screenshot of the selected target, including visible text?") : qsTranslate("DecisionWindow", "One screenshot of the Marvin test window, including visible text, was requested.")
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: scroll.width < 440 ? 1 : 2
                        uniformCellWidths: true
                        rowSpacing: 10
                        columnSpacing: 10
                        Fact {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            label: qsTranslate("DecisionWindow", "Data to share")
                            value: qsTranslate("DecisionWindow", "One PNG")
                            glyph: "camera"
                        }
                        Fact {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            label: qsTranslate("DecisionWindow", "Size")
                            value: dialog.d.geometry || qsTranslate("DecisionWindow", "480 px · up to 256 KiB")
                            glyph: "desktop"
                        }
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: qsTranslate("DecisionWindow", "Capture target")
                        value: dialog.d.target || qsTranslate("DecisionWindow", "Marvin R1.1 · Test window")
                        glyph: "monitor"
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: qsTranslate("DecisionWindow", "Sender")
                        value: dialog.d.dot ? qsTranslate("DecisionWindow", "Dot Vision · client identity unknown") : qsTranslate("DecisionWindow", "Unknown · via MCP")
                        glyph: "shield-check"
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: qsTranslate("DecisionWindow", "Recipient")
                        value: dialog.d.recipient || qsTranslate("DecisionWindow", "Unknown client · via MCP")
                        glyph: "shield-check"
                        ink: Theme.amber
                    }
                    Disclosure {
                        Layout.fillWidth: true
                        title: qsTranslate("DecisionWindow", "Request ID")
                        Txt {
                            text: dialog.d.requestId || ""
                            Layout.fillWidth: true
                            color: Theme.muted
                        }
                    }
                    Txt {
                        text: qsTranslate("DecisionWindow", "The next request requires new approval.")
                        Layout.fillWidth: true
                        color: Theme.muted
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "job"
                    Layout.fillWidth: true
                    spacing: 12
                    SectionTitle {
                        Layout.fillWidth: true
                        title: Theme.job(dialog.d.jobKind || "")
                        glyph: dialog.d.jobKind === "codex" ? "codex-branch" : dialog.d.jobKind === "backup" ? "database" : "hard-drives"
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 2
                        uniformCellWidths: true
                        Fact {
                            Layout.fillWidth: true
                            label: qsTranslate("DecisionWindow", "Status")
                            value: Theme.status(dialog.d.state)
                            glyph: "check-circle"
                            ink: Theme.tone(dialog.d.state)
                        }
                        Fact {
                            Layout.fillWidth: true
                            visible: dialog.d.jobKind !== "codex"
                            label: dialog.d.jobKind === "system_file_analysis" ? qsTranslate("DecisionWindow", "Entries checked") : dialog.d.jobKind === "edgpt_import" ? qsTranslate("DecisionWindow", "Files read") : qsTranslate("DecisionWindow", "Steps complete")
                            value: dialog.d.jobKind === "system_file_analysis" ? (dialog.d.scan_progress?.entries?.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU")) ?? qsTranslate("DecisionWindow", "No data")) : (dialog.d.checkpoint || 0) + " / " + (dialog.d.total || 0)
                            glyph: "list-checks"
                        }
                    }
                    Bar {
                        Layout.fillWidth: true
                        visible: !["codex","system_disk_scan","system_file_analysis"].includes(dialog.d.jobKind)
                        value: 100 * (dialog.d.checkpoint || 0) / Math.max(1, dialog.d.total || 0)
                    }
                    Fact {
                        Layout.fillWidth:true; visible: dialog.d.jobKind === "system_file_analysis" && dialog.d.scan_progress?.rate != null
                        glyph:"pulse"; label:qsTranslate("DecisionWindow", "Latest interval rate")
                        value:(dialog.d.scan_progress?.rate ?? 0).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",1)+qsTranslate("DecisionWindow", " entries/s")
                    }
                    Repeater {
                        model: dialog.d.result?.verified || dialog.d.result?.databases || []
                        Fact {
                            required property string modelData
                            Layout.fillWidth: true
                            label: qsTranslate("DecisionWindow", "Storage")
                            value: modelData + ".sqlite"
                            glyph: "database"
                            ink: Theme.green
                        }
                    }
                    Notice {
                        Layout.fillWidth: true
                        visible: !!dialog.d.error
                        warning: true
                        message: Theme.error(dialog.d.error)
                    }
                    Disclosure {
                        Layout.fillWidth: true
                        Pair {
                            Layout.fillWidth: true
                            label: qsTranslate("DecisionWindow", "Task")
                            value: dialog.d.id || ""
                        }
                        Pair {
                            visible: !!dialog.d.result?.backup_id
                            Layout.fillWidth: true
                            label: qsTranslate("DecisionWindow", "Copy", "alternative 1")
                            value: dialog.d.result?.backup_id || "—"
                        }
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "message"
                    Layout.fillWidth: true
                    Txt {
                        text: dialog.d.title || ""
                        strong: true
                        size: 18
                        Layout.fillWidth: true
                    }
                    RichBody {
                        objectName: "historyResponseBody"
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(350, Math.max(60, naturalHeight + 6))
                        rich: dialog.d.rich_response || ({})
                        dotRequest: dialog.d.origin === "dot_reply" ? dialog.d.dot_request : null
                        streamDetail: dialog.d.stream?.detail || ""
                        markdown: dialog.d.content_markdown || ""
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: qsTranslate("DecisionWindow", "Delivery")
                        value: Theme.status(dialog.d.delivery)
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: qsTranslate("DecisionWindow", "Source")
                        value: dialog.d.source || "—"
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }
        RowLayout {
            id: actions
            Layout.fillWidth: true
            Item {
                Layout.fillWidth: true
            }
            MarvinButton {
                text: qsTranslate("DecisionWindow", "Copy", "alternative 2")
                visible: dialog.kind === "message"
                glyph: "copy"
                onClicked: panel.copyResponse(dialog.d)
            }
            MarvinButton {
                visible: dialog.kind === "result" && (dialog.d.steps || []).includes("applied") && !dialog.rollback && !!dialog.plan.reversible
                text: qsTranslate("DecisionWindow", "Prepare rollback")
                enabled: !panel.action
                onClicked: panel.rollback(dialog.plan.operation_id)
            }
            MarvinButton {
                visible: dialog.kind === "result" && dialog.plan.action === "windows_command"
                         && ["approved", "running"].includes(dialog.d.state)
                text: qsTranslate("DecisionWindow", "Stop command")
                variant: "danger"
                onClicked: panel.cancelJob(dialog.d.task_id)
            }
            MarvinButton {
                visible: dialog.kind === "job" && dialog.d.jobKind !== "edgpt_import" && ["running", "queued"].includes(dialog.d.state)
                text: qsTranslate("DecisionWindow", "Cancel task")
                onClicked: {
                    panel.cancelJob(dialog.d.id);
                    panel.closeDialog();
                }
            }
            MarvinButton {
                id: deny
                objectName: "declineDecision"
                text: ["plan", "capture"].includes(dialog.kind) ? qsTranslate("DecisionWindow", "Deny") : qsTranslate("DecisionWindow", "Close")
                onClicked: dialog.dismiss()
            }
            MarvinButton {
                objectName: "approveDecision"
                visible: dialog.kind === "plan" || dialog.kind === "capture"
                enabled: !!dialog.consentKey && panel.presentedDecision === dialog.consentKey
                variant: "primary"
                text: dialog.kind === "capture" ? qsTranslate("DecisionWindow", "Allow once")
                      : dialog.plan.action === "windows_command" && dialog.plan.elevation
                        ? qsTranslate("DecisionWindow", "Request UAC") : dialog.plan.verification_code ? qsTranslate("DecisionWindow", "This command only") : qsTranslate("DecisionWindow", "Approve this plan")
                property string pressedId: ""
                property string pressedDigest: ""
                onPressed: {
                    pressedId = dialog.plan.operation_id || dialog.d.requestId || "";
                    pressedDigest = dialog.d.digest || "";
                }
                onClicked: {
                    if (dialog.kind === "plan")
                        panel.decide(pressedId, pressedDigest, true);
                    else if (dialog.kind === "capture" && pressedId === dialog.d.requestId)
                        panel.resolveCapture(true);
                }
            }
        }
    }
    onVisibleChanged: {
        animateVisibility();
        if (visible) {
            manualHeight = false;
            manualWidth = false;
            lastAuto = Qt.size(0,0);
            Qt.callLater(fitContent);
            scroll.contentY = 0;
            deny.forceActiveFocus();
        }
    }
}
