import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: progress
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinimizeButtonHint
    title: qsTranslate("InstallProgress", "Marvin update")
    width: Math.min(620, Math.max(300, Screen.desktopAvailableWidth - 24))
    height: Math.min(body.implicitHeight + header.height + 34, Math.max(220, Screen.desktopAvailableHeight - 24))
    color: "transparent"
    readonly property bool narrow: width < 510
    readonly property bool compact: width < 410
    readonly property bool showing: visible && visibility !== Window.Minimized
    readonly property string phase: panel.stage
    readonly property bool rollback: phase === "recovery" || phase === "restored"
    readonly property int group: ["waiting", "copy"].includes(phase) ? 0 :
        ["apply", "migrate", "switch"].includes(phase) ? 1 : 2
    readonly property color accent: rollback ? Theme.amber : Theme.blue
    readonly property string interrupted: ({
        copy: qsTranslate("InstallProgress", "preparing profile"), apply: qsTranslate("InstallProgress", "installing package"),
        switch: qsTranslate("InstallProgress", "switching profile"), probe: qsTranslate("InstallProgress", "checking startup"), commit: qsTranslate("InstallProgress", "finishing installation")
    })[panel.release.interrupted] || ""
    readonly property var description: ({
        waiting: [qsTranslate("InstallProgress", "Closing production Marvin"), qsTranslate("InstallProgress", "Waiting for current tasks to finish and Marvin to close."), qsTranslate("InstallProgress", "Next, we’ll save a working copy of the profile.")],
        copy: [qsTranslate("InstallProgress", "Saving profile"), qsTranslate("InstallProgress", "Preparing a copy for migration and local rollback."), qsTranslate("InstallProgress", "Next, we’ll install the verified package.")],
        apply: [qsTranslate("InstallProgress", "Installing new version"), qsTranslate("InstallProgress", "Applying the verified package. Duration unknown."), qsTranslate("InstallProgress", "Next, we’ll check that the installed version starts.")],
        migrate: [qsTranslate("InstallProgress", "Updating storage"), qsTranslate("InstallProgress", "Migrating and verifying data in a working copy of the profile."), qsTranslate("InstallProgress", "Next, we’ll switch to the prepared profile.")],
        switch: [qsTranslate("InstallProgress", "Switching profile"), qsTranslate("InstallProgress", "Connecting the verified copy. Original profile saved."), qsTranslate("InstallProgress", "Next, we’ll check that the installed version starts.")],
        probe: [qsTranslate("InstallProgress", "Checking startup"), qsTranslate("InstallProgress", "Waiting for the new version to respond and verifying storage."), qsTranslate("InstallProgress", "Next, we’ll check modules and connections.")],
        commit: [qsTranslate("InstallProgress", "Finishing installation"), qsTranslate("InstallProgress", "Startup verified. Saving update result."), qsTranslate("InstallProgress", "The updated Marvin will open next.")],
        returning: [qsTranslate("InstallProgress", "Package installed"), qsTranslate("InstallProgress", "Starting core Marvin features."), qsTranslate("InstallProgress", "The update results panel will open next.")],
        recovery: [qsTranslate("InstallProgress", "Restoring previous version"), panel.previousStage === "probe"
            ? qsTranslate("InstallProgress", "Candidate failed to confirm startup. Restoring files and original profile.")
            : qsTranslate("InstallProgress", "Checking installation files and restoring original profile."), qsTranslate("InstallProgress", "Next, we’ll check that the previous version opens.")],
        restored: [qsTranslate("InstallProgress", "Opening previous version"), qsTranslate("InstallProgress", "Files restored. Starting Marvin with the original profile."), qsTranslate("InstallProgress", "See the result in Control Center.")]
    })[phase] || [qsTranslate("InstallProgress", "Checking status after restart"), qsTranslate("InstallProgress", "Verifying installed files and profile."), qsTranslate("InstallProgress", "Wait for verification before restarting.")]
    onClosing: function(event) {
        if (!panel.mayClose()) {
            event.accepted = false
            showMinimized()
        }
    }
    Shortcut { sequence: "Escape"; onActivated: progress.showMinimized() }
    background: Rectangle { radius: 9; color: Theme.bg; border.color: Theme.border }

    Rectangle {
        id: header
        x: 1; y: 1; width: parent.width - 2
        height: progress.compact ? 79 : 46
        color: Theme.raised; topLeftRadius: 8; topRightRadius: 8
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.OpenHandCursor
            onPressed: progress.startSystemMove()
        }
        Txt {
            x: 14; y: progress.compact ? 7 : (parent.height-height)/2
            text: progress.title; size: 16; strong: true
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 9
            y: progress.compact ? 39 : 7
            MarvinButton { text: qsTranslate("InstallProgress", "Collapse"); implicitHeight: 32; typeSize: 16; onClicked: progress.showMinimized() }
            MarvinButton { text: qsTranslate("InstallProgress", "Close window"); implicitHeight: 32; typeSize: 16; onClicked: progress.close() }
        }
    }
    Flickable {
        id: viewport
        anchors { top: header.bottom; bottom: parent.bottom; left: parent.left; right: parent.right; margins: 1 }
        clip: true
        contentWidth: width; contentHeight: body.implicitHeight + 32
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        ColumnLayout {
            id: body
            x: 16; y: 16; width: viewport.width - 32; spacing: 14
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height
                spacing: 16
                Column {
                    Txt { text: qsTranslate("InstallProgress", "Installed"); size: 14; color: Theme.muted }
                    Txt { text: panel.release.current || "—"; strong: true; size: 18 }
                }
                Txt { text: "→"; color: Theme.muted; height: 42 }
                Column {
                    Txt { text: qsTranslate("InstallProgress", "Target version"); size: 14; color: Theme.muted }
                    Txt { text: panel.release.target || "—"; strong: true; size: 18 }
                }
                Item {
                    width: channel.implicitWidth + 16; height: 42
                    Rectangle {
                        width: parent.width; height: 26; anchors.verticalCenter: parent.verticalCenter
                        radius: 5; color: Theme.surface; border.color: Theme.border
                        Txt { id: channel; anchors.centerIn: parent; size: 14; strong: true; text: panel.release.channel || "—" }
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 7
                visible: !progress.rollback
                Repeater {
                    model: [qsTranslate("InstallProgress", "Prepare profile"), qsTranslate("InstallProgress", "Install package"), qsTranslate("InstallProgress", "Check startup")]
                    RowLayout {
                        required property int index
                        required property string modelData
                        readonly property bool active: index === progress.group
                        readonly property bool past: index < progress.group
                        readonly property color ink: past ? Theme.green : active ? Theme.blue : Theme.muted
                        spacing: 10
                        Txt { Layout.preferredWidth: 18; horizontalAlignment: Text.AlignHCenter
                            text: parent.past ? "✓" : parent.active ? "●" : "○"; size: 14; color: parent.ink }
                        Txt { text: parent.modelData; size: 15; strong: parent.active; color: parent.ink
                            Accessible.name: text + (parent.active ? qsTranslate("InstallProgress", ", current step") : parent.past ? qsTranslate("InstallProgress", ", complete") : qsTranslate("InstallProgress", ", upcoming")) }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: status.implicitHeight + 28
                radius: 7; color: Theme.surface; border.color: Theme.border
                Rectangle { width: 3; height: parent.height - 6; y: 3; radius: 2; color: progress.accent }
                ColumnLayout {
                    id: status
                    x: 18; y: 14; width: parent.width - 36; spacing: 7
                    GridLayout {
                        columns: progress.narrow || progress.rollback || headline.implicitWidth + elapsed.implicitWidth + 12 > status.width ? 1 : 2
                        Layout.fillWidth: true; rowSpacing: 8
                        Txt {
                            id: headline
                            Layout.fillWidth: true; size: 23; strong: true
                            text: progress.description[0]; color: progress.accent
                        }
                        Txt {
                            id: elapsed
                            property int seconds: panel.elapsed()
                            text: qsTranslate("InstallProgress", "At step ") + seconds + qsTranslate("InstallProgress", " s"); color: Theme.muted; size: 14
                            Timer {
                                running: progress.showing; interval: 1000; repeat: true; triggeredOnStart: true
                                onTriggered: elapsed.seconds = panel.elapsed()
                            }
                            Connections { target: panel; function onChanged() { elapsed.seconds = panel.elapsed() } }
                        }
                    }
                    Txt {
                        Layout.fillWidth: true; visible: !!progress.interrupted && ["recovery", "commit"].includes(progress.phase)
                        text: qsTranslate("InstallProgress", "Checking status after restart. Last recorded step — ") + progress.interrupted + "."
                    }
                    Txt { Layout.fillWidth: true; size: 16; text: progress.description[1] }
                    Rectangle {
                        Layout.fillWidth: true; Layout.topMargin: 5; implicitHeight: 10
                        color: Theme.raised; radius: 4
                        Rectangle {
                            width: parent.width * .306; height: parent.height; radius: 3
                            color: progress.accent
                            // Reuse the elapsed clock. Leave the scene idle between short movements.
                            x: (parent.width - width) * (panel.preferences.animations
                                ? Math.abs(elapsed.seconds % 4 - 2) / 2 : .5)
                            Behavior on x {
                                enabled: progress.showing && panel.preferences.animations
                                NumberAnimation { duration: 200; easing.type: Easing.InOutSine }
                            }
                        }
                    }
                    Txt { Layout.fillWidth: true; size: 16; text: progress.description[2] }
                }
            }
            MarvinButton {
                id: details
                variant: "link"; checkable: true; typeSize: 16; text: (checked ? "▼  " : "▶  ") + qsTranslate("InstallProgress", "Technical information")
                onCheckedChanged: Qt.callLater(function() { viewport.contentY = checked ? Math.max(0, viewport.contentHeight - viewport.height) : 0 })
            }
            Txt {
                Layout.fillWidth: true; visible: details.checked; size: 14
                text: qsTranslate("InstallProgress", "Channel  ") + (panel.release.channel || "—") + qsTranslate("InstallProgress", "\nVersions  ") + (panel.release.current || "—")
                    + "  →  " + (panel.release.target || "—") + qsTranslate("InstallProgress", "\nLast step  ") + progress.description[0]
            }
            Txt {
                Layout.fillWidth: true; size: 14; color: Theme.muted
                text: qsTranslate("InstallProgress", "Closing this window leaves the operation running. Return from the taskbar or Marvin Recovery in Start.")
            }
        }
    }
}
