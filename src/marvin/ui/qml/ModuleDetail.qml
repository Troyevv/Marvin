import QtQuick
import QtQuick.Layouts
import "ModulePages.js" as Pages

ColumnLayout {
    id: detail
    objectName: "moduleDetail"
    spacing: 24
    readonly property var m: shell.modules.find(item => item.name === shell.moduleId) || ({})
    readonly property bool system: shell.moduleId === "system"
    readonly property bool ed: shell.moduleId === "edgpt"
    readonly property bool desktop: shell.moduleId === "desktop"
    readonly property var tabs: system ? ["Оборудование", "Диски", "Процессы", "Автозагрузка", "Службы", "Приложения", "Сеть",
                                          "События"] : ed ? ["Сводка", "Корабль", "Материалы", "Миссии", "Сессии",
                                                             "Источники", "Справочник", "Полёт"] : []
    Connections {
        target: shell
        function onModuleIdChanged() {
            detail.tab = 0;
            detail.selectedDisk = "";
        }
    }
    property int tab: 0
    property string selectedDisk: ""
    readonly property var disks: panel.hardware.disks || []
    readonly property string drive: disks.some(d => d.path === selectedDisk) ? selectedDisk : (disks[0]?.path || "")
    function observation(key) {
        if (m.sections?.[key] !== undefined)
            return m.sections[key];
        return Pages.measurement(key, panel.hardware, m, disks, drive, panel.state);
    }
    MarvinButton {
        text: "Все модули"
        implicitHeight: 25
        glyph: "caret-left"
        variant: "link"
        onClicked: shell.go("modules")
    }
    RowLayout {
        Layout.fillWidth: true
        spacing: 14
        Layout.minimumHeight: 68
        Tile {
            glyph: m.icon || "cube"
            ink: Theme.moduleStyle(shell.moduleId).ink
            implicitWidth: 58
            implicitHeight: 58
        }
        Heading {
            Layout.fillWidth: true
            title: m.title || shell.moduleId
            subtitle: m.description || ""
        }
        Badge {
            text: m.state === "stopping" ? "Отключается…" : m.state === "starting" ? "Включается…" : m.state === "degraded" ? "Ошибка" : m.state === "running" ? "Активен" : "Отключён"
            ink: m.state === "running" ? Theme.green : Theme.muted
        }
        Switcher {
            objectName: "moduleDetailSwitch"
            label: m.builtin ? "Активировать подсистему" : "Включить модуль"
            checked: detail.ed ? !!m.collecting : m.state === "running"
            enabled: !panel.action && !["starting", "stopping"].includes(m.state)
            onClicked: panel.module(shell.moduleId, detail.ed ? !m.collecting : m.state !== "running")
        }
    }
    ModuleInstrument { visible: !detail.desktop && shell.moduleId !== "codex"; module:detail.m; Layout.fillWidth:true }
    Notice {
        visible: m.state !== "running" && shell.moduleId !== "codex"
        Layout.fillWidth: true
        warning: true
        message: m.error || "Модуль выключен. Фоновая работа остановлена, история сохранена."
    }
    Tabs {
        visible: tabs.length > 0
        Layout.bottomMargin: 20
        labels: detail.tabs
        selected: detail.tab
        onPick: index => detail.tab = index
        Layout.fillWidth: true
    }
    readonly property var volumeCards: observation("disks").cards || []
    readonly property var volume: volumeCards.find(row=>row.path === drive) || volumeCards[0] || ({})
    DriveCards {
        visible: detail.system && detail.tab === 1
        Layout.fillWidth: true
        volumes: detail.volumeCards
        selected: detail.drive
        onChoose: path => detail.selectedDisk = path
    }
    StorageAnalysis {
        visible: detail.system && detail.tab === 1
        Layout.fillWidth: true
        volume: detail.volume
        observation: detail.m.sections?.analyses?.[detail.drive] || ({})
    }
    readonly property bool lifecycleTab: system && (tab === 2 || tab === 5)
    Loader {
        active: detail.lifecycleTab
        visible: active
        Layout.fillWidth: true
        sourceComponent: LifecyclePage { processes: detail.tab === 2; running: detail.m.state === "running" }
    }
    Repeater {
        model: !detail.lifecycleTab && (system || ed) && !(ed && tab >= 5) ? Pages.groups(shell.moduleId, detail.tab) : []
        GridLayout {
            required property var modelData
            Layout.fillWidth: true
            columns: detail.width < 820 ? (modelData.length >= 3 ? 2 : 1) : modelData.length
            uniformCellWidths: true
            rowSpacing: 16
            columnSpacing: 16
            Repeater {
                model: parent.modelData
                ProviderSection {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spec: modelData
                    observation: detail.observation(spec.id)
                    moduleEnabled: detail.ed ? !!detail.m.collecting : detail.m.state === "running"
                    stage: detail.ed ? "R2" : "R3"
                    onOpenTab: index => detail.tab = index
                }
            }
        }
    }
    Loader {
        active: detail.ed && detail.tab === 5
        visible: active
        Layout.fillWidth: true
        sourceComponent: EdSources { module: detail.m }
    }
    Loader {
        active: detail.ed && detail.tab === 7
        visible: active
        Layout.fillWidth: true
        source: active ? "GameplayPage.qml" : ""
    }
    Notebook {
        visible: detail.ed && detail.tab === 6
        Layout.fillWidth: true
        entries: detail.m.sections?.notebook?.cards || []
    }
    Loader {
        active: shell.moduleId === "codex"
        visible: active
        Layout.fillWidth: true
        source: active ? "CodexPage.qml" : ""
    }
    Repeater {
        model: ["system", "desktop", "edgpt", "codex", "dot"].includes(shell.moduleId)
               ? [] : panel.grants.filter(grant => grant.owner === shell.moduleId)
        GrantRow {
            required property var modelData
            Layout.fillWidth: true
            grantName: modelData.name
        }
    }
    DesktopPage {
        visible: desktop
        Layout.fillWidth: true
    }
    ColumnLayout {
        Layout.fillWidth: true
        Disclosure {
            visible: detail.system || detail.ed || detail.desktop || shell.moduleId === "codex"
            Layout.fillWidth: true; title: "Источник данных"
            Pair {
                Layout.fillWidth: true; label: "Источник"
                value: detail.ed ? "Журналы Elite Dangerous и Status.json" : detail.desktop ? "Рабочий стол Windows" : detail.system ? "Диагностика Windows" : "Codex"
            }
            Pair {
                visible: !detail.desktop; Layout.fillWidth: true; label: "Хранилище"
                value: detail.ed ? "edgpt.sqlite" : detail.system ? "system.sqlite" : "codex.sqlite"
            }
        }
        MarvinButton {
            text: "Инструменты и доступ"
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.go("settings", "", 1)
        }
    }
}
