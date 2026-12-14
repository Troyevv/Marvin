import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import QtQuick.Dialogs

ColumnLayout {
    id: settings
    spacing: 20
    Heading {
        Layout.fillWidth: true
        title: qsTranslate("SettingsPage", "Settings")
        subtitle: qsTranslate("SettingsPage", "Connection, permissions, response window and data storage.")

    }
    GridLayout {
        Layout.fillWidth: true
        columns: width >= 580 ? 2 : 1
        columnSpacing: 28
        rowSpacing: 12
        MarvinButton {
            objectName: "openOnboarding"
            text: panel.state.onboarding?.mode === "paused" ? qsTranslate("SettingsPage", "Continue setup") : qsTranslate("SettingsPage", "Initial setup")
            glyph: "plug"
            onClicked: shell.go("onboarding")
        }
        LanguageChoice {
            Layout.alignment: Qt.AlignRight
            Layout.preferredWidth: 260
            Layout.maximumWidth: 300
        }
    }
    Tabs {
        Layout.fillWidth: true
        compact: settings.width < 820
        labels: [qsTranslate("SettingsPage", "Connection"), qsTranslate("SettingsPage", "Access"), qsTranslate("SettingsPage", "Response window"), qsTranslate("SettingsPage", "Data"), qsTranslate("SettingsPage", "Application"), qsTranslate("SettingsPage", "Personalisation")]
        icons: ["plug", "shield-check", "desktop", "database", "gear-six","monitor"]
        Layout.bottomMargin: settings.width > 820 ? 22 : 28
        selected: shell.settingsTab
        onPick: index => shell.settingsTab = index
    }
    Loader {
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [connection, access, appearance, storage, application, personalisation][shell.settingsTab]
    }
    Component { id: personalisation; Personalisation {} }
    FileDialog {
        id: reportDialog
        title: qsTranslate("SettingsPage", "Diagnostic report")
        fileMode: FileDialog.SaveFile
        defaultSuffix: "json"
        nameFilters: ["JSON (*.json)"]
        onAccepted: panel.exportDiagnostics(selectedFile.toString())
    }
    Component {
        id: connection
        ServerConnection {}
    }
    Component {
        id: access
        AccessPage {}
    }
    Component {
        id: appearance
        GridLayout {
            columns: settings.width < 790 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            Card {
                Layout.fillWidth: true
                Layout.preferredWidth: 737
                Layout.alignment: Qt.AlignTop
                spacing: 18
                Txt {
                    text: qsTranslate("SettingsPage", "Response window appearance")
                    strong: true
                    size: 17
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: qsTranslate("SettingsPage", "Monitor")
                    description: panel.overlayGeometry.missingScreen
                        ? qsTranslate("SettingsPage", "Display disconnected. Using primary") : panel.overlayGeometry.screen || ""
                    Choice {
                        objectName: "overlay-monitor"
                        readonly property var ids: [""].concat(panel.screens, ["@active"],
                            panel.overlayGeometry.missingScreen ? [panel.preferences.screen] : [])
                        model: ids.map(id => id === "" ? qsTranslate("SettingsPage", "Primary") : id === "@active" ? qsTranslate("SettingsPage", "Active application") : id)
                        currentIndex: Math.max(0, ids.indexOf(ids.includes(panel.preferences.screen) ? panel.preferences.screen : panel.overlayGeometry.selectedScreen))
                        onActivated: index => panel.preference("screen", ids[index])
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: qsTranslate("SettingsPage", "Window width")
                    description: panel.preferences.widthMode === "adaptive" ? qsTranslate("SettingsPage", "Reports expand for tables and charts") : qsTranslate("SettingsPage", "Same for every response")
                    Choice {
                        objectName: "overlay-widthMode"
                        model: [qsTranslate("SettingsPage", "Fixed"), qsTranslate("SettingsPage", "Fit content")]
                        currentIndex: panel.preferences.widthMode === "adaptive" ? 1 : 0
                        onActivated: index => panel.preference("widthMode", index ? "adaptive" : "fixed")
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    title: qsTranslate("SettingsPage", "Window height")
                    description: panel.preferences.heightMode === "fixed" ? qsTranslate("SettingsPage", "Same for every response") : qsTranslate("SettingsPage", "Fit response up to the limit")
                    Choice {
                        objectName: "overlay-heightMode"
                        model: [qsTranslate("SettingsPage", "Automatic"), qsTranslate("SettingsPage", "Fixed")]
                        currentIndex: panel.preferences.heightMode === "fixed" ? 1 : 0
                        onActivated: index => panel.preference("heightMode", index ? "fixed" : "auto")
                    }
                }
                component RangeSetting: ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Pair {
                        Layout.fillWidth: true
                        label: modelData[1]
                        value: Math.round(slider.value) + modelData[4]
                    }
                    RangeControl {
                        id: slider
                        objectName: "overlay-" + modelData[0]
                        Accessible.name: modelData[1]
                        Layout.fillWidth: true
                        from: modelData[2]
                        to: modelData[3]
                        value: panel.preferences[modelData[0]]
                        stepSize: 1
                        onMoved: panel.setNumber(modelData[0], Math.round(value))
                    }
                }
                Repeater {
                    model: [["font",qsTranslate("SettingsPage", "Text size"),15,24," px"],["duration",qsTranslate("SettingsPage", "Display time"),3,120,qsTranslate("SettingsPage", " s")]]
                    RangeSetting {}
                }
                Disclosure {
                    objectName: "overlayDetails"; Layout.fillWidth: true; title: qsTranslate("SettingsPage", "Dimensions and style")
                    Repeater {
                        model: [
                            ["width", panel.preferences.widthMode === "adaptive" ? qsTranslate("SettingsPage", "Simple response width") : qsTranslate("SettingsPage", "Card width"),320,800," px"],
                            ["maxHeightPercent", panel.preferences.heightMode === "fixed" ? qsTranslate("SettingsPage", "Window height") : qsTranslate("SettingsPage", "Maximum height"),20,90,"%"],
                            ["opacity",qsTranslate("SettingsPage", "Opacity"),60,100,"%"],["offset",qsTranslate("SettingsPage", "Edge margin"),0,100," px"]
                        ]
                        RangeSetting {}
                    }
                }
                SettingRow {
                    Layout.fillWidth: true
                    visible: !!panel.preferences.animations
                    title: qsTranslate("SettingsPage", "Show text gradually")
                    Switcher {
                        objectName: "overlay-typingEnabled"
                        label: qsTranslate("SettingsPage", "Show text gradually")
                        checked: panel.preferences.typingEnabled
                        onClicked: panel.preference("typingEnabled", checked)
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: panel.preferences.typingEnabled && panel.preferences.animations
                    Pair { Layout.fillWidth: true; label: qsTranslate("SettingsPage", "Typing speed"); value: panel.preferences.typingSpeed + qsTranslate("SettingsPage", " chars/s") }
                    RangeControl {
                        objectName: "overlay-typingSpeed"
                        Accessible.name: qsTranslate("SettingsPage", "Typing speed")
                        Layout.fillWidth: true; from: 20; to: 240; stepSize: 1
                        value: panel.preferences.typingSpeed
                        onMoved: panel.setNumber("typingSpeed", Math.round(value))
                    }
                }
                MarvinButton {
                    objectName: "resetOverlay"
                    text: qsTranslate("SettingsPage", "Restore defaults")
                    glyph: "arrows-clockwise"
                    onClicked: panel.resetOverlay()
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 16
                Card {
                    Layout.fillWidth: true
                    Txt {
                        text: qsTranslate("SettingsPage", "Preview")
                        size: 17
                        strong: true
                    }
                    Rectangle {
                        id: stage
                        property bool longExample: false
                        property bool dismissed: false
                        Layout.fillWidth: true
                        implicitHeight: Math.max(175, (preview.height + 2*preview.margin) * preview.scale + 18)
                        color: "#111317"
                        radius: 9
                        clip: true
                        AnswerCard {
                            id: preview
                            objectName: "inlineAnswerPreview"
                            readonly property real margin: panel.overlayGeometry.margin ?? panel.preferences.offset
                            readonly property real fit: Math.min(1, (stage.width - 16) / Math.max(490,width+2*margin))
                            visible: !stage.dismissed
                            width: panel.widthForAnswer(message, panel.preferences.widthMode, panel.preferences.width, panel.preferences.font, panel.overlayGeometry.availableWidth || panel.preferences.width)
                            height: boundedHeight(panel.overlayGeometry.maxHeight || 510)
                            scale: fit
                            transformOrigin: Item.TopLeft
                            x: 8 + margin * fit + Math.max(0,stage.width-16-(width+2*margin)*fit) * (panel.preferences.anchor % 3)/2
                            y: 6 + margin * fit + Math.max(0,stage.height - 12 - (height + 2*margin)*fit) * Math.floor(panel.preferences.anchor / 3)/2
                            opacity: panel.preferences.opacity / 100
                            message: stage.longExample ? panel.longPreviewContent : panel.previewContent
                            onPinRequested: pinned = !pinned
                            onCloseRequested: reason => {
                                if (reason === "history") shell.go("history")
                                else stage.dismissed = true
                            }
                        }
                        MarvinButton {
                            visible: stage.dismissed
                            anchors.centerIn: parent
                            text: qsTranslate("SettingsPage", "Open preview")
                            onClicked: stage.dismissed = false
                        }
                    }
                    Pair { Layout.fillWidth: true; label: qsTranslate("SettingsPage", "Responses and notifications"); value: picker.selectedLabel }
                    PositionPicker {
                        id: picker
                        Layout.fillWidth: true
                        popupWidth: shell.liveAnswerSize.width || preview.width
                        popupHeight: shell.liveAnswerSize.height || preview.height
                    }
                    MarvinButton {
                        objectName: "previewOverlay"
                        text: qsTranslate("SettingsPage", "Show response window")
                        glyph: "monitor"
                        onClicked: stage.longExample ? panel.previewLongAnswer() : panel.previewAnswer()
                    }
                    MarvinButton {
                        objectName: "previewNotification"
                        text: qsTranslate("SettingsPage", "Show notification")
                        glyph: "monitor"
                        enabled: !panel.preferences.dnd
                        hint: panel.preferences.dnd ? qsTranslate("SettingsPage", "Do not disturb is on") : ""
                        onClicked: panel.previewNotification()
                    }
                    MarvinButton {
                        Layout.fillWidth: true
                        text: stage.longExample ? qsTranslate("SettingsPage", "Short example") : qsTranslate("SettingsPage", "Long response example")
                        glyph: "file-text"
                        objectName: "toggleLongPreview"
                        onClicked: { stage.longExample = !stage.longExample; stage.dismissed = false; panel.updateOpenPreview(stage.longExample) }
                    }
                }
                Card {
                    Layout.fillWidth: true
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Do not disturb")
                        description: qsTranslate("SettingsPage", "Standard responses stay queued")
                        Switcher {
                            objectName: "overlay-dnd"
                            label: qsTranslate("SettingsPage", "Do not disturb")
                            checked: panel.preferences.dnd
                            onClicked: panel.preference("dnd", checked)
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Interface animations")
                        Switcher {
                            objectName: "overlay-animations"
                            label: qsTranslate("SettingsPage", "Interface animations")
                            checked: panel.preferences.animations
                            onClicked: panel.preference("animations", checked)
                        }
                    }
                }
            }
        }
    }
    Component {
        id: storage
        GridLayout {
            columns: settings.width < 760 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            Card {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                Layout.preferredWidth: 737
                spacing: 18
                Txt {
                    text: qsTranslate("SettingsPage", "History and retention")
                    strong: true
                    size: 17
                }
                Repeater {
                    model: [["messages", qsTranslate("SettingsPage", "Marvin responses")], ["audit", qsTranslate("SettingsPage", "Audit log")]]
                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        title: modelData[1]
                        Choice {
                            model: [7, 14, 30, 90, 180, 365].map(v => v + qsTranslate("SettingsPage", " d"))
                            currentIndex: [7, 14, 30, 90, 180, 365].indexOf(panel.state.retention?.[modelData[0]] ?? (
                                                                                modelData[0] === "audit" ? 180 : 30))
                            onActivated: index => panel.keepDays(modelData[0], [7, 14, 30, 90, 180, 365][index])
                        }
                    }
                }
                Pair {
                    Layout.fillWidth: true
                    label: qsTranslate("SettingsPage", "Diagnostic snapshots")
                    value: qsTranslate("SettingsPage", "System collection history")
                }
                Pair {
                    Layout.fillWidth: true
                    label: qsTranslate("SettingsPage", "Game Journals")
                    value: qsTranslate("SettingsPage", "No automatic deletion")
                }
                Notice {
                    Layout.fillWidth: true
                    message: qsTranslate("SettingsPage", "Active tasks, pending responses, plans and rollback data are retained.")
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 16
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 15
                    Txt {
                        text: qsTranslate("SettingsPage", "Local data")
                        strong: true
                        size: 17
                    }
                    Txt {
                        readonly property var stores: panel.state.storage || []
                        text: stores.length ? (stores.reduce((total, item) => total + item.bytes, 0) / 1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2) + qsTranslate("SettingsPage", " MB") : "—"
                        size: 29
                        strong: true
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: qsTranslate("SettingsPage", "Storage usage")
                        Repeater {
                            model: panel.state.storage || []
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Pair {
                                    Layout.fillWidth: true
                                    label: modelData.label || modelData.name + ".sqlite"
                                    value: (modelData.bytes / 1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2) + qsTranslate("SettingsPage", " MB")
                                }
                                Bar {
                                    Layout.fillWidth: true
                                    value: 100 * modelData.bytes / Math.max(1, (panel.state.storage || []).reduce((n, s) => n
                                                                                                                            + s.bytes,
                                    0))
                                }
                            }
                        }
                    }
                }
                Card {
                    Layout.fillWidth: true
                    Txt {
                        text: qsTranslate("SettingsPage", "Diagnostic report")
                        strong: true
                        size: 17
                    }
                    Txt {
                        text: qsTranslate("SettingsPage", "Module status, route and component versions.")
                        Layout.fillWidth: true
                        color: Theme.muted
                    }
                    MarvinButton {
                        text: qsTranslate("SettingsPage", "Download JSON")
                        glyph: "download-simple"
                        onClicked: reportDialog.open()
                    }
                    MarvinButton {
                        text: qsTranslate("SettingsPage", "Backup")
                        glyph: "database"
                        enabled: !panel.action
                        onClicked: {
                            panel.startJob("backup");
                            shell.go("tasks");
                        }
                    }
                    MarvinButton {
                        text: qsTranslate("SettingsPage", "Verify storage")
                        glyph: "check-circle"
                        enabled: !panel.action
                        onClicked: {
                            panel.startJob("verify_storage");
                            shell.go("tasks");
                        }
                    }
                }
            }
        }
    }
    Component {
        id: application
        GridLayout {
            columns: settings.width < 780 ? 1 : 2
            columnSpacing: 20
            rowSpacing: 16
            UpdateCard {
                Layout.fillWidth: true
                Layout.columnSpan: parent.columns
                visible: !!panel.state.updates?.enabled
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 737
                Layout.alignment: Qt.AlignTop
                spacing: 18
                MarvinButton {
                    visible: !!panel.state.updates?.enabled
                    objectName: "openPrTesting"
                    text: qsTranslate("SettingsPage", "PR Testing…")
                    glyph: "arrow-square-out"
                    onClicked: panel.openPrTesting()
                }
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 20
                    Txt {
                        text: qsTranslate("SettingsPage", "Startup and behaviour")
                        strong: true
                        size: 17
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Start with Windows")
                        description: panel.state.updates?.enabled ? qsTranslate("SettingsPage", "For the current Windows user") : qsTranslate("SettingsPage", "Available in installed Marvin")
                        Switcher {
                            label: qsTranslate("SettingsPage", "Autostart")
                            enabled: !!panel.state.updates?.enabled
                            checked: !!panel.state.updates?.autostart
                            onClicked: panel.updateAction("autostart", checked ? "on" : "off")
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Start minimised")
                        description: qsTranslate("SettingsPage", "On next launch with system tray")
                        Switcher {
                            checked: panel.preferences.startHidden
                            label: qsTranslate("SettingsPage", "Start minimised")
                            onClicked: panel.preference("startHidden", checked)
                        }
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: qsTranslate("SettingsPage", "Closing window")
                        value: qsTranslate("SettingsPage", "Hide in tray")
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Interface animations")
                        description: qsTranslate("SettingsPage", "Transitions, indicators and response window")
                        Switcher {
                            label: qsTranslate("SettingsPage", "Interface animations")
                            checked: panel.preferences.animations
                            onClicked: panel.preference("animations", checked)
                        }
                    }
                    SettingRow {
                        Layout.fillWidth: true
                        title: qsTranslate("SettingsPage", "Interface scale")
                        Choice {
                            model: ["85%", "100%", "110%", "125%", "150%"]
                            currentIndex: [85, 100, 110, 125, 150].indexOf(panel.preferences.scale)
                            onActivated: index => panel.setNumber("scale", [85, 100, 110, 125, 150][index])
                        }
                    }
                    MarvinButton {
                        objectName: "quitRuntime"
                        text: qsTranslate("SettingsPage", "Exit application")
                        glyph: "power"
                        onClicked: panel.quitRuntime()
                    }
                }
                Card {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.minimumHeight: 237
                    Txt {
                        text: qsTranslate("SettingsPage", "Emergency stop")
                        size: 17
                        strong: true
                    }
                    Txt {
                        text: qsTranslate("SettingsPage", "Disables remote access locally.")
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                    Choice {
                        model: ["Ctrl+Alt+Pause", "Ctrl+Alt+F12"]
                        currentIndex: model.indexOf(panel.preferences.hotkey)
                        onActivated: index => panel.preference("hotkey", model[index])
                    }
                    Txt {
                        visible: !!panel.keyError
                        text: panel.keyError
                        color: Theme.amber
                        Layout.fillWidth: true
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.preferredWidth: 447
                Layout.alignment: Qt.AlignTop
                spacing: 18
                Card {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 447
                    Layout.alignment: Qt.AlignTop
                    Txt {
                        text: qsTranslate("SettingsPage", "About Marvin")
                        strong: true
                        size: 17
                    }
                    Txt {
                        text: qsTranslate("SettingsPage", "Version ") + marvinVersion
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                    MarvinButton {
                        text: qsTranslate("SettingsPage", "Project repository")
                        variant: "link"
                        onClicked: panel.link("https://github.com/Troyevv/Marvin")
                    }
                    Disclosure {
                        Layout.fillWidth: true; title: qsTranslate("SettingsPage", "Technical information"); expanded: !!panel.state.helper?.retry
                        MarvinButton {
                            text: qsTranslate("SettingsPage", "Specification")
                            variant: "link"
                            onClicked: panel.link("https://github.com/Troyevv/Marvin/blob/main/docs/SPEC_V1.md")
                        }
                        Txt {
                            text: qsTranslate("SettingsPage", "Native worker")
                            strong: true
                            size: 16
                        }
                        Txt {
                            text: panel.state.helper?.message || qsTranslate("SettingsPage", "Waiting for runtime")
                            color: Theme.muted
                            Layout.fillWidth: true
                        }
                        MarvinButton {
                            visible: panel.state.helper?.retry || false
                            text: panel.state.helper?.state === "optional" ? qsTranslate("SettingsPage", "Install component") : qsTranslate("SettingsPage", "Retry preparation")
                            onClicked: panel.retryHelper()
                        }
                    }
                }
                Card {
                    Layout.fillWidth: true
                    Layout.minimumHeight: 180
                    SectionTitle {
                        Layout.fillWidth: true
                        glyph: "database"
                        title: qsTranslate("SettingsPage", "Local profile")
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: qsTranslate("SettingsPage", "Retention")
                        value: qsTranslate("SettingsPage", "On this PC")
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: qsTranslate("SettingsPage", "Active modules")
                        value: shell.activeModules + " / " + shell.modules.length
                    }
                }
            }
        }
    }
}
