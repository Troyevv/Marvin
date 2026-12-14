import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: monitor
    objectName: "dotMonitoring"
    spacing: 16
    enabled: !panel.dotSaving
    property int tab: shell.dotTab
    onTabChanged: shell.dotTab = tab
    Connections { target: shell; function onDotTabChanged() { monitor.tab = shell.dotTab } }
    property string draft: ""
    Connections {
        target: panel
        function onDotLoaded(action) {
            if (action === "request")
                monitor.draft = "";
        }
    }
    readonly property var snapshot: panel.dot
    readonly property var p: snapshot.preferences || ({})
    readonly property bool wide: width >= 850
    readonly property bool paused: shell.modules.some(m => m.name === "dot" && m.paused)
    readonly property bool dotOn: shell.modules.some(m => m.name === "dot" && m.state === "running")
    function save(key, value) {
        let patch = {};
        patch[key] = value;
        panel.dotAction("settings", "", patch);
    }
    Component.onCompleted: panel.dotAction("read", "", {})
    RowLayout {
        Layout.fillWidth: true
        spacing: 14
        DotMark {
            Layout.preferredWidth: 58
            Layout.preferredHeight: 58
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Txt {
                text: monitor.tab === 4 ? qsTranslate("DotMonitor", "Dot initiative") : "Dot"
                strong: true
                size: 34
            }
            Txt {
                visible: monitor.tab !== 4
                text: qsTranslate("DotMonitor", "Personal background assistant")
                color: Theme.muted
                Layout.fillWidth: true
            }
        }
        Badge {
            visible: monitor.width > 550
            text: monitor.paused ? qsTranslate("DotMonitor", "Module paused") : monitor.dotOn ? qsTranslate("DotMonitor", "Module enabled") : qsTranslate("DotMonitor", "Module disabled")
            ink: monitor.dotOn ? Theme.blue : Theme.muted
        }
        Switcher {
            label: checked ? qsTranslate("DotMonitor", "Disable Dot and revoke its permissions") : qsTranslate("DotMonitor", "Enable Dot module")
            checked: monitor.dotOn || monitor.paused
            enabled: !panel.action
            onClicked: panel.module("dot", !(monitor.dotOn || monitor.paused))
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: panel.dotReadFailed
        warning: true
        message: qsTranslate("DotMonitor", "Could not refresh device information.")
        MarvinButton {
            text: qsTranslate("DotMonitor", "Retry")
            glyph: "arrows-clockwise"
            onClicked: panel.dotAction("read", shell.selectedBriefing, {})
        }
    }
    Flow {
        Layout.fillWidth: true
        Layout.preferredHeight: childrenRect.height
        spacing: 6
        Repeater {
            model: [[qsTranslate("DotMonitor", "Monitoring"), "pulse"], [qsTranslate("DotMonitor", "Briefing"), "book-open"], [qsTranslate("DotMonitor", "Access"), "shield-check"], [qsTranslate("DotMonitor", "Requests"), "chat-text"], [qsTranslate("DotMonitor", "Initiative"), "shield-check"]]
            MarvinButton {
                required property int index
                required property var modelData
                objectName: "dotTab" + index
                selected: index === monitor.tab
                text: modelData[0]
                glyph: modelData[1]
                onClicked: monitor.tab = index
            }
        }
    }
    Loader {
        id: view
        visible: !panel.dotReadFailed || !!monitor.snapshot.preferences
        Layout.fillWidth: true
        Layout.preferredHeight: item ? item.implicitHeight : 0
        sourceComponent: [watch, brief, access, requests, initiative][monitor.tab]
        onLoaded: if (Theme.motion(view, true))
            enter.restart()
        NumberAnimation {
            id: enter
            target: view
            property: "opacity"
            from: .55
            to: 1
            duration: Theme.motion(view, true)
            easing.type: Theme.easing
        }
    }
    Component {
        id: initiative
        DotInitiative { controller: monitor }
    }
    Component {
        id: watch
        DotWatch {
            controller: monitor
        }
    }
    Component {
        id: brief
        DotPolicy {
            controller: monitor
            accessPage: false
        }
    }
    Component {
        id: access
        DotPolicy {
            controller: monitor
            accessPage: true
        }
    }
    Component {
        id: requests
        DotRequests {
            controller: monitor
        }
    }
}
