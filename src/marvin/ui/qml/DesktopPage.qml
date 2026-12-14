import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: desk
    spacing: 16
    readonly property color ink: Theme.moduleStyle("desktop").ink
    readonly property bool wide: width >= 980
    readonly property bool running: detail.m.state === "running"
    readonly property var targets: panel.desktopTargets
    readonly property var displays: targets.filter(t => t.kind === "display")
    readonly property var windows: targets.filter(t => t.kind === "window")
    readonly property var selection: targets.find(t => t.id === panel.desktopFilter) || null
    readonly property var front: windows.find(t => t.active) || null
    readonly property var info: panel.desktopInfo
    readonly property var history: info.history || []
    readonly property var last: history[0] || ({})
    readonly property bool active: info.phase !== "idle" && !!info.phase
    readonly property var subject: active ? info.current || ({}) : last
    readonly property string outcome: active ? info.phase : last.status || "idle"
    readonly property bool success: outcome === "prepared"
    readonly property bool failed: !active && !!last.status && !success
    readonly property color signal: active ? (info.phase === "consent" ? Theme.amber : Theme.blue) : success ? Theme.green : failed ? Theme.danger : ink
    readonly property var names: ({
            idle: qsTranslate("DesktopPage", "Waiting for request"),
            resolving: qsTranslate("DesktopPage", "Checking target"),
            consent: qsTranslate("DesktopPage", "Consent required"),
            capturing: qsTranslate("DesktopPage", "Capturing"),
            delivering: qsTranslate("DesktopPage", "Sharing image"),
            prepared: qsTranslate("DesktopPage", "Screenshot ready"),
            cancelled: qsTranslate("DesktopPage", "Request cancelled"),
            permission_denied: qsTranslate("DesktopPage", "Access denied"),
            timeout: qsTranslate("DesktopPage", "Timed out"),
            stale_target: qsTranslate("DesktopPage", "Target changed"),
            unsupported: qsTranslate("DesktopPage", "Capture unavailable"),
            source_unavailable: qsTranslate("DesktopPage", "Source unavailable"),
            busy: qsTranslate("DesktopPage", "Capture busy"),
            size_limit: qsTranslate("DesktopPage", "Size limit exceeded")
        })
    readonly property var hints: ({
            idle: qsTranslate("DesktopPage", "The assistant can request one frame of the selected target."),
            resolving: qsTranslate("DesktopPage", "Checking that the selected window or monitor is available."),
            consent: qsTranslate("DesktopPage", "Check the target and recipient in the local window."),
            capturing: qsTranslate("DesktopPage", "Windows is capturing the specified target."),
            delivering: qsTranslate("DesktopPage", "Checking target and permission before sharing."),
            prepared: qsTranslate("DesktopPage", "PNG ready for the recipient."),
            stale_target: qsTranslate("DesktopPage", "Refresh the list and request another screenshot of the target."),
            timeout: qsTranslate("DesktopPage", "Another attempt requires new consent."),
            permission_denied: qsTranslate("DesktopPage", "Check permissions before requesting again."),
            unsupported: qsTranslate("DesktopPage", "This environment does not support the selected capture method."),
            cancelled: qsTranslate("DesktopPage", "A new request is required."),
            source_unavailable: qsTranslate("DesktopPage", "Check that the window is open and Windows is unlocked."),
            busy: qsTranslate("DesktopPage", "Wait for the current request to finish."),
            size_limit: qsTranslate("DesktopPage", "Request a smaller desktop area.")
        })
    readonly property real maxDelay: Math.max(1, ...history.map(e => e.elapsed_ms || 0))
    readonly property var captureGrant: panel.grants.find(g => g.name === "desktop_capture") || ({})
    readonly property int stage: ["resolving", "consent", "capturing", "delivering"].indexOf(active ? info.phase : failed ? last.end_phase : "")
    function duration(ms) {
        return ms == null ? "—" : (ms / 1000).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2) + qsTranslate("DesktopPage", " s");
    }
    function refreshOnOpen() {
        if (visible && running && panel.desktopInventoryState === "unloaded")
            panel.refreshDesktop();
    }
    Component.onCompleted: Qt.callLater(refreshOnOpen)
    onVisibleChanged: Qt.callLater(refreshOnOpen)
    onRunningChanged: Qt.callLater(refreshOnOpen)

    GridLayout {
        Layout.fillWidth: true
        columns: desk.wide ? 2 : 1
        columnSpacing: 16
        rowSpacing: 14
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: desk.wide ? desk.width * .56 : desk.width
            pad: 20
            spacing: 11
            RowLayout {
                Layout.fillWidth: true
                SectionTitle {
                    Layout.fillWidth: true
                    title: qsTranslate("DesktopPage", "Desktop map")
                    glyph: "desktop-focus"
                    ink: desk.ink
                }
                Txt {
                    visible: desk.displays.length > 0
                    text: qsTranslate("DesktopPage", "Displays: ") + desk.displays.length + (desk.width > 800 && panel.desktopObservedAt ? "  ·  " + Theme.observationTime(panel.desktopObservedAt) : "")
                    color: Theme.muted
                    size: 13
                }
                MarvinButton {
                    glyph: "arrows-clockwise"
                    hint: qsTranslate("DesktopPage", "Refresh displays and windows")
                    Accessible.name: hint
                    variant: "ghost"
                    enabled: desk.running && panel.desktopInventoryState !== "loading"
                    onClicked: panel.refreshDesktop()
                }
            }
            DesktopMap {
                objectName: "desktopMap"
                enabled: desk.running
                Layout.fillWidth: true
                displays: desk.displays
                activeWindow: desk.front
                selection: desk.selection
                request: desk.active ? desk.subject : null
                inventoryState: panel.desktopInventoryState
            }
            Flow {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: desk.displays
                    MarvinButton {
                        required property var modelData
                        enabled: desk.running
                        selected: panel.desktopFilter === modelData.id
                        text: modelData.label + (modelData.primary ? qsTranslate("DesktopPage", " · primary") : "") + " · " + modelData.dpi + " DPI"
                        hint: qsTranslate("DesktopPage", "Physical coordinates: ") + modelData.bounds.x + ", " + modelData.bounds.y
                        typeSize: 13
                        onClicked: panel.restrictDesktop(modelData.id)
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Txt {
                    Layout.fillWidth: true
                    strong: true
                    text: qsTranslate("DesktopPage", "Application windows")
                    size: 16
                }
                Badge { text: String(desk.windows.length); visible: desk.windows.length > 0 }
                MarvinButton {
                    text: desk.width < 630 ? qsTranslate("DesktopPage", "Test window") : qsTranslate("DesktopPage", "Open test window")
                    variant: "link"
                    onClicked: panel.showCaptureFixture()
                }
            }
            ListView {
                id: windowList
                objectName: "desktopWindowList"
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(3, desk.windows.length) * 47
                visible: count > 0
                clip: true
                model: desk.windows
                ScrollBar.vertical: MarvinScrollBar {}
                delegate: AbstractButton {
                    id: win
                    objectName: "window-" + modelData.id
                    required property var modelData
                    readonly property bool chosen: modelData.id === panel.desktopFilter
                    width: windowList.width - 10
                    height: 46
                    hoverEnabled: true
                    activeFocusOnTab: true
                    enabled: desk.running && !modelData.minimized
                    Accessible.name: modelData.label + " · PID " + modelData.pid + (chosen ? qsTranslate("DesktopPage", " · Selected") : "")
                    onActiveFocusChanged: if (activeFocus)
                        windowList.positionViewAtIndex(index, ListView.Contain)
                    required property int index
                    onClicked: panel.restrictDesktop(modelData.id)
                    background: Rectangle {
                        radius: 5
                        color: win.chosen ? Theme.selected : win.hovered ? Theme.hover : "transparent"
                        border.width: win.visualFocus ? 2 : 0
                        border.color: Theme.blue
                    }
                    contentItem: RowLayout {
                        spacing: 9
                        Item {
                            Layout.preferredWidth: 32
                            Layout.preferredHeight: 32
                            Image {
                                id: appIcon
                                anchors.fill: parent
                                source: win.modelData.icon || ""
                                visible: status === Image.Ready
                            }
                            Glyph {
                                anchors.centerIn: parent
                                visible: appIcon.status !== Image.Ready
                                symbol: "desktop"
                                color: desk.ink
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            Txt {
                                Layout.fillWidth: true
                                text: win.modelData.label
                                strong: true
                                elide: Text.ElideRight
                                wrapMode: Text.NoWrap
                            }
                            Txt {
                                text: win.modelData.bounds.width + " × " + win.modelData.bounds.height + " px"
                                size: 12
                                color: Theme.muted
                            }
                        }
                        Badge {
                            visible: !!win.modelData.active || !!win.modelData.minimized
                            text: win.modelData.minimized ? qsTranslate("DesktopPage", "Minimised") : qsTranslate("DesktopPage", "Focused")
                            ink: win.modelData.minimized ? Theme.muted : Theme.green
                        }
                        Glyph {
                            width: 17
                            height: 17
                            symbol: win.chosen ? "check-circle" : "circle"
                            color: win.chosen ? Theme.blue : Theme.muted
                        }
                    }
                }
            }
            Txt {
                visible: !desk.windows.length
                Layout.fillWidth: true
                color: Theme.muted
                text: panel.desktopInventoryState === "unavailable" ? qsTranslate("DesktopPage", "Check the Windows session and refresh the list.") : qsTranslate("DesktopPage", "No windows available yet.")
            }
            Txt {
                visible: !!desk.front
                Layout.fillWidth: true
                size: 12
                color: Theme.muted
                text: qsTranslate("DesktopPage", "Focus shown at last refresh.")
            }
            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Theme.border
            }
            RowLayout {
                Layout.fillWidth: true
                Glyph {
                    symbol: "crosshair"
                    color: desk.ink
                }
                Txt {
                    Layout.fillWidth: true
                    text: panel.desktopFilter ? qsTranslate("DesktopPage", "Restriction · ") + (desk.selection?.label || qsTranslate("DesktopPage", "Target unavailable")) : qsTranslate("DesktopPage", "Assistant selects target")
                    strong: true
                }
                MarvinButton {
                    visible: !!panel.desktopFilter
                    variant: "link"
                    text: qsTranslate("DesktopPage", "Remove restriction")
                    onClicked: panel.restrictDesktop("")
                }
            }
            Txt {
                Layout.fillWidth: true
                size: 13
                color: panel.desktopFilter && (!desk.selection || desk.selection.minimized) ? Theme.amber : Theme.muted
                text: !panel.desktopFilter ? qsTranslate("DesktopPage", "Select a monitor or window to restrict the allowed target.") : !desk.selection || desk.selection.minimized ? qsTranslate("DesktopPage", "Source unavailable. Choose another target or remove the restriction.") : qsTranslate("DesktopPage", "Allowed area: ") + desk.selection.bounds.width + " × " + desk.selection.bounds.height + " px · (" + desk.selection.bounds.x + ", " + desk.selection.bounds.y + ")"
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: desk.wide ? desk.width * .42 : desk.width
            spacing: 14
            Card {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12
                pad: 22
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop {
                        position: 0
                        color: Qt.tint(Theme.surface, Qt.rgba(desk.signal.r, desk.signal.g, desk.signal.b, .09))
                    }
                    GradientStop {
                        position: 1
                        color: Theme.surface
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Glyph {
                        symbol: "desktop-focus"
                        Layout.preferredWidth: 38
                        Layout.preferredHeight: 38
                        color: desk.signal
                    }
                    Txt {
                        Layout.fillWidth: true
                        text: qsTranslate("DesktopPage", "One-time capture")
                        size: 17
                        strong: true
                    }
                    Badge {
                        text: "PNG"
                        ink: desk.signal
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    text: desk.running ? (!desk.active && !desk.last.status && !desk.captureGrant.enabled ? qsTranslate("DesktopPage", "Access blocked") : desk.names[desk.outcome] || qsTranslate("DesktopPage", "Request complete")) : qsTranslate("DesktopPage", "Capture off")
                    size: desk.width < 650 ? 25 : 31
                    strong: true
                    color: Theme.text
                }
                Txt {
                    Layout.fillWidth: true
                    text: desk.running ? (!desk.active && !desk.last.status && !desk.captureGrant.enabled ? qsTranslate("DesktopPage", "Allow Windows screenshot requests below.") : desk.hints[desk.outcome] || "") : qsTranslate("DesktopPage", "Enable the module for new requests.")
                    color: Theme.muted
                }
                DesktopPipeline {
                    Layout.fillWidth: true
                    stage: desk.stage
                    working: desk.active
                    success: desk.success
                    failed: desk.failed
                    ink: desk.signal
                }
                RowLayout {
                    visible: desk.success && desk.running
                    Layout.fillWidth: true
                    spacing: 16
                    ColumnLayout {
                        spacing: 1
                        Txt {
                            text: qsTranslate("DesktopPage", "After approval")
                            color: Theme.muted
                            size: 12
                        }
                        Txt {
                            text: desk.duration(desk.subject.after_consent_ms)
                            size: 23
                            strong: true
                        }
                    }
                    ColumnLayout {
                        spacing: 1
                        Txt {
                            text: qsTranslate("DesktopPage", "PNG size")
                            color: Theme.muted
                            size: 12
                        }
                        Txt {
                            text: desk.subject.png_bytes ? Math.ceil(desk.subject.png_bytes / 1024) + qsTranslate("DesktopPage", " KiB") : "—"
                            size: 23
                            strong: true
                        }
                    }
                }
                Txt {
                    visible: !!desk.subject.target
                    Layout.fillWidth: true
                    text: (desk.subject.target || "") + "  ·  " + (desk.subject.geometry || "")
                    strong: true
                }
                Txt {
                    visible: !!desk.subject.recipient
                    Layout.fillWidth: true
                    text: desk.subject.recipient || ""
                    size: 13
                    color: Theme.muted
                }
            }
            Card {
                Layout.fillWidth: true
                spacing: 8
                pad: 18
                SectionTitle {
                    title: qsTranslate("DesktopPage", "Permissions")
                    glyph: "shield-check"
                    ink: Theme.blue
                }
                GrantRow {
                    Layout.fillWidth: true
                    grantName: "desktop_metadata"
                }
                GrantRow {
                    Layout.fillWidth: true
                    grantName: "desktop_capture"
                }
            }
        }
    }
    Card {
        Layout.fillWidth: true
        spacing: 10
        pad: 20
        RowLayout {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: qsTranslate("DesktopPage", "Request history")
                glyph: "clock"
                ink: desk.ink
            }
            Txt {
                text: qsTranslate("DesktopPage", "Metadata only")
                size: 13
                color: Theme.muted
            }
        }
        Txt {
            visible: !desk.history.length
            Layout.fillWidth: true
            text: qsTranslate("DesktopPage", "No completed requests yet. Target, result and processing time will appear here.")
            color: Theme.muted
        }
        Repeater {
            model: desk.history
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true
                spacing: 7
                readonly property bool ok: modelData.status === "prepared"
                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: Theme.border
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: desk.width >= 700 ? 4 : 2
                    columnSpacing: 14
                    rowSpacing: 5
                    Txt {
                        text: Theme.observationTime(modelData.requested_at)
                        size: 14
                        color: Theme.muted
                    }
                    Txt {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 240
                        strong: true
                        text: modelData.target || qsTranslate("DesktopPage", "Screenshot request")
                    }
                    RowLayout {
                        Glyph {
                            Layout.preferredWidth: 17
                            Layout.preferredHeight: 17
                            symbol: ok ? "check-circle" : "warning"
                            color: ok ? Theme.green : Theme.amber
                        }
                        Txt {
                            text: desk.names[modelData.status] || qsTranslate("DesktopPage", "Unknown result")
                            color: ok ? Theme.green : Theme.amber
                        }
                    }
                    Txt {
                        Layout.minimumWidth: 90
                        horizontalAlignment: Text.AlignRight
                        text: desk.duration(modelData.elapsed_ms)
                        strong: true
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Txt {
                        Layout.fillWidth: true
                        text: (modelData.recipient || "") + (modelData.png_bytes ? "  ·  " + Math.ceil(modelData.png_bytes / 1024) + qsTranslate("DesktopPage", " KiB") : "")
                        size: 13
                        color: Theme.muted
                    }
                    Rectangle {
                        visible: desk.history.length > 1 && desk.wide
                        Layout.preferredWidth: 100
                        height: 4
                        radius: 2
                        color: Theme.border
                        Accessible.name: qsTranslate("DesktopPage", "Duration relative to the longest request listed")
                        Rectangle {
                            width: parent.width * (modelData.elapsed_ms || 0) / desk.maxDelay
                            height: 4
                            radius: 2
                            color: ok ? Theme.green : Theme.amber
                        }
                    }
                }
            }
        }
    }
}
