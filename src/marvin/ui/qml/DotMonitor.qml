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
                text: monitor.tab === 4 ? "Инициатива Dot" : "Dot"
                strong: true
                size: 34
            }
            Txt {
                visible: monitor.tab !== 4
                text: "Персональный фоновый ассистент"
                color: Theme.muted
                Layout.fillWidth: true
            }
        }
        Badge {
            visible: monitor.width > 550
            text: monitor.paused ? "Модуль приостановлен" : monitor.dotOn ? "Модуль включён" : "Модуль выключен"
            ink: monitor.dotOn ? Theme.blue : Theme.muted
        }
        Switcher {
            label: checked ? "Выключить Dot и отозвать его права" : "Включить модуль Dot"
            checked: monitor.dotOn || monitor.paused
            enabled: !panel.action
            onClicked: panel.module("dot", !(monitor.dotOn || monitor.paused))
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: panel.dotReadFailed
        warning: true
        message: "Не удалось обновить сведения с устройства."
        MarvinButton {
            text: "Повторить"
            glyph: "arrows-clockwise"
            onClicked: panel.dotAction("read", shell.selectedBriefing, {})
        }
    }
    Flow {
        Layout.fillWidth: true
        Layout.preferredHeight: childrenRect.height
        spacing: 6
        Repeater {
            model: [["Мониторинг", "pulse"], ["Брифинг", "book-open"], ["Доступ", "shield-check"], ["Запросы", "chat-text"], ["Инициатива", "shield-check"]]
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
