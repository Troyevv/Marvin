import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: detail
    spacing: 18
    readonly property var m: shell.modules.find(item => item.name === shell.moduleId) || ({})
    readonly property bool system: shell.moduleId === "system"
    readonly property bool ed: shell.moduleId === "edgpt"
    readonly property bool desktop: shell.moduleId === "desktop"
    readonly property var tabs: system ? ["Оборудование", "Диски", "Процессы", "Автозагрузка", "Службы", "Приложения", "Сеть",
                                          "События"] : ed ? ["Сводка", "Корабль", "Материалы", "Миссии", "Сессии",
                                                             "Источники", "Справочник"] : []
    property int tab: 0
    readonly property var tables: {
        const sys = [[], [["Файлы для проверки", ["Файл / папка", "Размер", "Последнее изменение", "Доступ"],
                           ["Сканировать диск", "Посмотреть план очистки", "Запросить чтение"]]], [["Процессы",
                                                                                                    ["Процесс", "CPU",
                                                                                                     "Память", "Категория"],
                                                                                                    ["Завершить"]]],
                     [["Запускаются вместе с Windows", ["Приложение", "Издатель", "Влияние", "Состояние"],
                       ["Отключить"]]], [["Службы Windows", ["Служба", "Состояние", "Тип запуска", "Доступ"],
                                          ["Остановить"]], ["Планировщик задач", ["Задача", "Расписание",
                                                                                  "Следующий запуск", "Состояние"], []]],
                     [["Установленные приложения", ["Приложение", "Издатель", "На диске", "Установлено"], ["Удалить"]]],
                     [["Сетевые интерфейсы", ["Адаптер", "Состояние", "Локальный адрес", "Тип"], ["Проверить сеть"]]],
                     [["События Windows", ["Время", "Уровень", "Источник", "Сообщение"], []]]];
        const game = [[["Последняя сессия", ["Время", "Кредиты", "Материалы"], []], ["Состояние корабля", ["Корпус", "Щит",
                                                                                                           "Топливо"],
                                                                                     []], ["Данные командира", ["Флот",
                                                                                                                "Инженеры",
                                                                                                                "Награды"],
                                                                                           []]], [["Основные модули",
                                                                                                   ["Модуль", "Класс",
                                                                                                    "Модификация",
                                                                                                    "Состояние"], []],
                                                                                                  ["Флот", ["Корабль",
                                                                                                            "Местоположение",
                                                                                                            "Статус"],
                                                                                                   []], ["Груз",
                                                                                                         ["Товар", "Количество",
                                                                                                          "Тип"], []]],
                      [["Материалы", ["Материал", "Категория", "Класс", "Запас"], []]], [["Активные миссии", ["Миссия", "Прогресс",
                                                                                                              "Срок"], []]],
                      [["Сессии и изменения", ["Сессия", "Длительность", "Кредиты", "Покрытие"], ["Сравнить период"]]],
                      [], [["Личный справочник", ["Запись", "Категория", "Система"], ["Добавить", "Архив"]]]];
        return system ? (sys[tab] || []) : ed ? (game[tab] || []) : [];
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
            implicitWidth: 50
            implicitHeight: 50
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
    GridLayout {
        visible: system && tab === 0
        Layout.fillWidth: true
        columns: detail.width < 800 ? 2 : 4
        uniformCellWidths: true
        columnSpacing: 14
        Repeater {
            model: 4
            MetricCard {
                spark: false
                Layout.fillWidth: true
            }
        }
    }
    GridLayout {
        visible: system && tab === 0
        Layout.fillWidth: true
        columns: detail.width < 800 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Txt {
                text: "Рабочая станция"
                strong: true
                size: 17
            }
            Pair {
                Layout.fillWidth: true
                label: "Процессор"
                value: panel.hardware.cpuName || "—"
            }
            Pair {
                Layout.fillWidth: true
                label: "Видеокарта"
                value: panel.hardware.gpuName || "Датчик недоступен"
            }
            Pair {
                Layout.fillWidth: true
                label: "Видеопамять"
                value: Theme.gb(panel.hardware.vramTotal) + " ГБ"
            }
            Pair {
                Layout.fillWidth: true
                label: "Оперативная память"
                value: Theme.gb(panel.hardware.ramTotal) + " ГБ"
            }
            Pair {
                Layout.fillWidth: true
                label: "Процессы"
                value: Theme.metric(panel.hardware.processes)
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Txt {
                text: "Состояние системы"
                strong: true
                size: 17
            }
            Pair {
                Layout.fillWidth: true
                label: "Температура CPU"
                value: panel.hardware.cpuTemp == null ? "Нет датчика" : Theme.metric(panel.hardware.cpuTemp) + " °C"
            }
            Pair {
                Layout.fillWidth: true
                label: "Температура GPU"
                value: panel.hardware.gpuTemp == null ? "Нет датчика" : Theme.metric(panel.hardware.gpuTemp) + " °C"
            }
            Txt {
                text: panel.state.helper?.message || "Ожидание состояния исполнителя"
                Layout.fillWidth: true
                color: Theme.muted
            }
            MarvinButton {
                visible: panel.state.helper?.retry || false
                text: "Повторить подготовку"
                onClicked: panel.retryHelper()
            }
        }
    }
    DiskCard {
        visible: system && tab === 1
        Layout.fillWidth: true
    }
    Card {
        visible: ed && (tab === 0 || tab === 5)
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Tile {
                glyph: "planet"
                ink: Theme.amber
            }
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: tab === 0 ? "Местоположение" : "Источники игры"
                    strong: true
                    size: 18
                }
                Txt {
                    text: tab === 0 ? "Нет данных о системе и станции" : "Status.json"
                    color: Theme.muted
                }
            }
            Badge {
                text: m.source_available ? "Источник доступен" : "Нет источника"
                ink: m.source_available ? Theme.green : Theme.amber
            }
        }
        Pair {
            Layout.fillWidth: true
            label: "Сборщик"
            value: m.state === "running" ? "Работает" : "Остановлен"
        }
        Pair {
            Layout.fillWidth: true
            label: "Игра"
            value: m.game_running == null ? "Нет наблюдения" : m.game_running ? "Запущена" : "Не запущена"
        }
        Pair {
            Layout.fillWidth: true
            label: "Ревизия источника"
            value: Theme.metric(m.revision)
        }
    }
    GridLayout {
        visible: ed && tab === 0
        Layout.fillWidth: true
        columns: detail.width < 780 ? 2 : 4
        uniformCellWidths: true
        Repeater {
            model: ["Корабль", "Кредиты", "Топливо", "Миссии"]
            Card {
                required property string modelData
                Layout.fillWidth: true
                Txt {
                    text: modelData
                    color: Theme.muted
                }
                Txt {
                    text: "—"
                    size: 26
                    strong: true
                }
            }
        }
    }
    Card {
        visible: ed && tab === 5
        Layout.fillWidth: true
        Txt {
            text: "Журналы и импорт"
            size: 17
            strong: true
        }
        Txt {
            text: m.source_path || "Источник не задан"
            Layout.fillWidth: true
            color: Theme.muted
        }
        MarvinButton {
            text: "Выбрать папку журналов"
            enabled: m.state === "running"
            onClicked: panel.chooseJournal()
        }
        MarvinButton {
            text: "Импортировать историю · R2"
            enabled: false
        }
    }
    Repeater {
        model: detail.tables
        TableSection {
            required property var modelData
            Layout.fillWidth: true
            title: modelData[0]
            headers: modelData[1]
            actions: modelData[2]
            stage: detail.system ? "R3" : "R2"
            glyph: detail.system ? (["cpu", "hard-drives", "stack", "power", "gear-six", "cube", "plugs-connected",
                                     "clock-counter-clockwise"][detail.tab]) : (["planet", "cube", "database",
                                                                                 "list-checks",
                                                                                 "clock-counter-clockwise",
                                                                                 "folder-open",
                                                                                 "book-open"][detail.tab])
            reason: detail.system ? "Провайдер Windows будет доступен в R3." :
                                    "Данные раздела будут доступны после подключения провайдера EDGPT в R2."
        }
    }
    DesktopPage {
        visible: desktop
        Layout.fillWidth: true
    }
    Notice {
        visible: system && tab === 0
        Layout.fillWidth: true
        message: "Недоступные датчики отображаются без показаний. Обновление выполняется при открытом обзоре или странице оборудования."
    }
    Card {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: "Инструменты и доступ"
            glyph: "shield-check"
            subtitle: (m.tools || []).length + " инструментов в реестре модуля"
        }
        Disclosure {
            Layout.fillWidth: true
            title: "Названия инструментов MCP"
            Repeater {
                model: m.tools || []
                Txt {
                    required property string modelData
                    text: modelData
                    color: Theme.muted
                    Layout.fillWidth: true
                    font.family: Qt.platform.os === "windows" ? "Consolas" : "DejaVu Sans Mono"
                }
            }
        }
        MarvinButton {
            text: "Открыть разрешения"
            glyph: "shield-check"
            variant: "link"
            onClicked: shell.go("settings", "", 1)
        }
    }
}
