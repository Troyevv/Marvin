import QtQuick
import QtQuick.Layouts
import "ModulePages.js" as Pages

ColumnLayout {
    id: detail
    spacing: 22
    readonly property var m: shell.modules.find(item => item.name === shell.moduleId) || ({})
    readonly property bool system: shell.moduleId === "system"
    readonly property bool ed: shell.moduleId === "edgpt"
    readonly property bool desktop: shell.moduleId === "desktop"
    readonly property var tabs: system ? ["Оборудование", "Диски", "Процессы", "Автозагрузка", "Службы", "Приложения", "Сеть",
                                          "События"] : ed ? ["Сводка", "Корабль", "Материалы", "Миссии", "Сессии",
                                                             "Источники", "Справочник"] : []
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
        const external = m.sections?.[key];
        if (external !== undefined)
            return external;
        const h = panel.hardware, empty = "—";
        const size = v => v == null ? empty : Theme.gb(v) + " ГБ";
        const temp = v => v == null ? empty : Theme.metric(v) + " °C";
        const fields = a => a.map(t => ({
            text: t
        }));
        switch (key) {
        case "cpu":
            return {
                value: h.cpu == null ? empty : Theme.metric(h.cpu) + " %",
                detail: h.cpuName
            };
        case "gpu":
            return {
                value: h.gpu == null ? empty : Theme.metric(h.gpu) + " %",
                detail: h.gpuName
            };
        case "ram":
            return {
                value: size(h.ramUsed),
                detail: "Всего " + size(h.ramTotal)
            };
        case "temperature":
            return {
                value: temp(h.cpuTemp),
                detail: h.cpuTemp == null ? "Нет показаний датчика" : "Датчик доступен"
            };
        case "workstation":
            return {
                badge: "Локальный профиль",
                fields: fields([h.osName || empty, h.cpuName || empty, h.gpuName || empty, size(h.vramTotal), size(
                                    h.ramTotal), disks.map(d => d.path).join(", ") || empty])
            };
        case "health":
            return {
                fields: fields([h.uptime || empty, temp(h.gpuTemp), empty, empty]),
                callout: panel.state.helper?.message || "Ожидание сведений"
            };
        case "disks":
            return {
                cards: disks.map(d => ({
                    title: d.path,
                    path: d.path,
                    detail: d.type,
                    percent: d.percent,
                    foot: size(d.free) + " свободно · " + size(d.used) + " занято"
                }))
        };
        case "storage":
            return {
            title: "Распределение места" + (drive ? " на " + drive : "")
        };
        case "sources":
            return {
            rows: [["Status.json", m.source_time || empty, m.revision ? "Ревизия " + m.revision : empty,
            {
            text: m.source_available ? "Доступен" : "Нет источника",
            badge: true,
            tone: m.source_available ? "success" : "warning"
        }
            ]]
        };
        case "journal":
            return {
            path: m.source_path
        };
        default:
            return {};
        }
        }
            MarvinButton {
            text: "Все модули"
            glyph: "caret-left"
            variant: "link"
            onClicked: shell.go("modules")
        }
            RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Tile {
            glyph: m.icon || "cube"
            ink: ed ? Theme.amber : Theme.blue
            implicitWidth: 58
            implicitHeight: 58
        }
            Heading {
            Layout.fillWidth: true
            title: m.title || shell.moduleId
            subtitle: m.description || ""
        }
            Badge {
            text: m.state === "running" ? "● Активен" : "Отключён"
            ink: m.state === "running" ? Theme.green : Theme.muted
        }
            Switcher {
            label: "Включить модуль"
            checked: m.state === "running"
            enabled: !panel.action
            onClicked: panel.module(shell.moduleId, m.state !== "running")
        }
        }
            Notice {
            visible: m.state !== "running"
            Layout.fillWidth: true
            warning: true
            message: m.error || "Модуль выключен. Фоновая работа остановлена, история сохранена."
        }
            Tabs {
            visible: tabs.length > 0
            labels: detail.tabs
            selected: detail.tab
            onPick: index => detail.tab = index
            Layout.fillWidth: true
        }
            Repeater {
            model: system || ed ? Pages.groups(shell.moduleId, detail.tab) : []
            GridLayout {
            required property var modelData
            Layout.fillWidth: true
            columns: detail.width < 660 ? (modelData.length >= 3 ? 2 : 1) : modelData.length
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
            moduleEnabled: detail.m.state === "running"
            stage: detail.ed ? "R2" : "R3"
            selectedDisk: detail.drive
            onDiskSelected: path => detail.selectedDisk = path
            onJournalRequested: panel.chooseJournal()
        }
        }
        }
        }
            DesktopPage {
            visible: desktop
            Layout.fillWidth: true
        }
            RowLayout {
            Layout.fillWidth: true
            Glyph {
            symbol: "database"
            width: 16
            height: 16
        }
            Txt {
            Layout.fillWidth: true
            text: detail.system ? "system.sqlite" : detail.ed ? "edgpt.sqlite · Journal / Status.json" :
            "Windows · рабочий стол"
            size: 13
            color: Theme.muted
        }
            MarvinButton {
            text: "Инструменты и доступ"
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.go("settings", "", 1)
        }
        }
        }
