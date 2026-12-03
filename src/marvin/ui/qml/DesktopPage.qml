import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: desk
    spacing: 20
    readonly property var imageGrant: panel.grants.find(g => g.name === "image") || ({})
    readonly property var targets: detail.m.targets || [panel.captureTarget]
    property int selected: 0
    readonly property var target: targets[selected] || ({})
    GridLayout {
        Layout.fillWidth: true
        columns: desk.width < 540 ? 1 : 3
        uniformCellWidths: true
        columnSpacing: 16
        Repeater {
            model: [["Выключено", "Нет доступа к окнам и вводу", "shield-check"], ["Наблюдение",
                                                                                   "Чтение по одноразовому согласию",
                                                                                   "eye"], ["Управление",
                                                                                            "Ввод в пределах выбранной сессии · R4",
                                                                                            "cursor"]]
            Card {
                required property var modelData
                required property int index
                Layout.fillWidth: true
                Layout.minimumHeight: 144
                readonly property bool selectable: index < 2 && !!desk.imageGrant.available
                readonly property bool selected: index === (desk.imageGrant.enabled ? 1 : 0)
                color: selected ? "#212630" : Theme.surface
                border.color: selected ? "#6578a4" : Theme.border
                RowLayout {
                    Layout.fillWidth: true
                    Glyph {
                        symbol: modelData[2]
                        color: selected ? Theme.blue : Theme.muted
                    }
                    Item {
                        Layout.fillWidth: true
                    }
                    Glyph {
                        symbol: selected ? "check-circle" : "circle"
                        color: selected ? Theme.blue : Theme.muted
                        width: 15
                        height: 15
                    }
                }
                Txt {
                    text: modelData[0]
                    strong: true
                    size: 17
                }
                Txt {
                    text: modelData[1]
                    color: Theme.muted
                    Layout.fillWidth: true
                    size: 14
                }
                TapHandler {
                    enabled: selectable
                    onTapped: panel.grant("image", index === 1)
                }
                activeFocusOnTab: selectable
                Keys.onReturnPressed: if (selectable)
                                          panel.grant("image", index === 1)
                Accessible.role: Accessible.RadioButton
                Accessible.checked: selected
                Accessible.name: modelData[0]
                Accessible.onPressAction: if (selectable)
                                              panel.grant("image", index === 1)
            }
        }
    }
    Notice {
        visible: !desk.imageGrant.enabled
        Layout.fillWidth: true
        message: "Наблюдение выключено. Для запроса снимка включите наблюдение и подтвердите передачу в локальном окне."
    }
    GridLayout {
        Layout.fillWidth: true
        columns: desk.width < 820 ? 1 : 2
        columnSpacing: 18
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.preferredWidth: 710
            spacing: 15
            SectionTitle {
                Layout.fillWidth: true
                title: "Доступные окна"
                subtitle: "Цель одноразового запроса снимка."
                glyph: "desktop"
            }
            Repeater {
                model: desk.targets
                Card {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    Layout.minimumHeight: 78
                    color: index === desk.selected ? "#222735" : "#1a1d23"
                    border.color: index === desk.selected ? "#536489" : Theme.border
                    pad: 13
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 12
                        Tile {
                            glyph: "monitor"
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            Txt {
                                Layout.fillWidth: true
                                text: modelData.title || ""
                                strong: true
                            }
                            Txt {
                                Layout.fillWidth: true
                                text: modelData.detail || ""
                                size: 13
                                color: Theme.muted
                            }
                        }
                        Glyph {
                            symbol: index === desk.selected ? "check-circle" : "circle"
                            color: Theme.blue
                        }
                    }
                    TapHandler {
                        onTapped: desk.selected = index
                    }
                    activeFocusOnTab: true
                    Keys.onReturnPressed: desk.selected = index
                    Accessible.name: modelData.title || ""
                    Accessible.role: Accessible.RadioButton
                    Accessible.checked: index === desk.selected
                    Accessible.onPressAction: desk.selected = index
                }
            }
            Item {
                Layout.fillHeight: true
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.preferredWidth: 474
            spacing: 16
            SectionTitle {
                Layout.fillWidth: true
                title: "Область доступа"
                glyph: "shield-check"
            }
            Badge {
                text: desk.imageGrant.enabled ? "Однократное согласие" : "Не выдана"
                ink: desk.imageGrant.enabled ? Theme.blue : Theme.muted
            }
            Pair {
                Layout.fillWidth: true
                label: "Приложение"
                value: desk.target.application || "—"
            }
            Pair {
                Layout.fillWidth: true
                label: "ID процесса"
                value: String(desk.target.pid || "—")
            }
            Pair {
                Layout.fillWidth: true
                label: "Чувствительные данные"
                value: desk.target.sensitivity || "Содержимое окна"
            }
            Pair {
                Layout.fillWidth: true
                label: "Передача снимка"
                value: desk.imageGrant.enabled ? "По согласию" : "Выключена"
            }
            Txt {
                text: "Продолжительность сеанса"
                color: Theme.muted
            }
            Choice {
                model: ["Сеанс управления · R4"]
                enabled: false
                Layout.fillWidth: true
            }
            MarvinButton {
                Layout.fillWidth: true
                text: "Разрешить управление · R4"
                enabled: false
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: desk.width < 650 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 18
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Наблюдение окна"
                glyph: "eye"
            }
            Badge {
                text: "Нет актуального наблюдения"
            }
            Txt {
                Layout.fillWidth: true
                text: "Снимок тестового окна запрашивается инструментом ChatGPT. Перед передачей Marvin покажет окно согласия."
                color: Theme.muted
            }
            MarvinButton {
                text: "Структура окна · R4"
                enabled: false
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Буфер обмена"
                glyph: "copy"
            }
            Txt {
                Layout.fillWidth: true
                text: "Отдельное разрешение и подтверждение защищают содержимое буфера обмена."
                color: Theme.muted
            }
            MarvinButton {
                text: "Запросить содержимое · R4"
                enabled: false
            }
        }
    }
}
