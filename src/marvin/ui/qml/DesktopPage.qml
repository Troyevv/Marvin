import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: desk
    spacing: 16
    readonly property var imageGrant: panel.grants.find(g => g.name === "image") || ({})
    GridLayout {
        Layout.fillWidth: true
        columns: desk.width < 680 ? 1 : 3
        uniformCellWidths: true
        columnSpacing: 14
        Repeater {
            model: [["Выключено", "Нет доступа к окнам и вводу", "shield-check"], ["Наблюдение",
                                                                                   "Один снимок тестового окна по согласию",
                                                                                   "eye"], ["Управление",
                                                                                            "Ввод в пределах выбранной сессии · R4",
                                                                                            "cursor"]]
            Card {
                required property var modelData
                required property int index
                Layout.fillWidth: true
                Layout.fillHeight: true
                border.color: index === (desk.imageGrant.enabled ? 1 : 0) ? Theme.blue : Theme.border
                Glyph {
                    symbol: modelData[2]
                }
                MarvinButton {
                    text: modelData[0]
                    variant: "link"
                    enabled: index !== 2 && !!desk.imageGrant.available
                    onClicked: panel.grant("image", index === 1)
                }
                Txt {
                    text: modelData[1]
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: desk.width < 730 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 16
        rowSpacing: 14
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Доступные окна"
                glyph: "desktop"
            }
            Txt {
                text: "Marvin R1.1 · Тестовое окно"
                color: Theme.text
                Layout.fillWidth: true
            }
            Txt {
                text: "Цель probe_get_image. Выбор других окон появится в R4."
                color: Theme.muted
                Layout.fillWidth: true
            }
        }
        Card {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Область доступа"
                glyph: "shield-check"
            }
            Pair {
                Layout.fillWidth: true
                label: "Запрос снимка"
                value: desk.imageGrant.enabled ? "По согласию" : "Закрыт"
            }
            Pair {
                Layout.fillWidth: true
                label: "Управление вводом"
                value: "Недоступно · R4"
            }
            MarvinButton {
                text: "Разрешить управление"
                enabled: false
            }
        }
        Card {
            Layout.fillWidth: true
            SectionTitle {
                Layout.fillWidth: true
                title: "Наблюдение окна"
                glyph: "eye"
            }
            Txt {
                text: "Каждый запрос снимка из ChatGPT открывает отдельное локальное окно разрешения."
                Layout.fillWidth: true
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
                text: "Запрос содержимого будет доступен с провайдером Desktop."
                Layout.fillWidth: true
                color: Theme.muted
            }
            MarvinButton {
                text: "Запросить содержимое"
                enabled: false
            }
        }
    }
}
