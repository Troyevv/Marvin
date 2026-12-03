import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: notebook
    required property var entries
    property bool archived: false
    readonly property var selectedRows: entries.filter(entry => !!entry.archived === archived && (category.currentIndex
                                                                                                  === 0 || category.currentText
                                                                                                  === entry.category)
                                                                && (entry.title + " " + entry.detail).toLowerCase(
                                                                    ).includes(search.text.trim().toLowerCase()))
    spacing: 18
    RowLayout {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: "Личный справочник"
            subtitle: "Пользовательские записи хранятся отдельно от телеметрии."
        }
        MarvinButton {
            text: "Добавить запись · R2"
            enabled: false
        }
    }
    GridLayout {
        Layout.fillWidth: true
        Layout.topMargin: 16
        Layout.bottomMargin: 42
        columns: notebook.width > 600 ? 2 : 1
        columnSpacing: 20
        Tabs {
            labels: ["Записи", "Архив"]
            selected: notebook.archived ? 1 : 0
            onPick: index => notebook.archived = index === 1
            Layout.preferredWidth: 180
        }
        Entry {
            id: search
            Layout.alignment: Qt.AlignRight
            Layout.preferredWidth: Math.min(320, notebook.width)
            placeholderText: "Система, ресурс или текст записи"
        }
        Choice {
            id: category
            Layout.columnSpan: parent.columns
            Layout.fillWidth: true
            model: ["Все категории", "Базы и избранное", "Торговцы материалами", "Места фарма", "Инженеры",
                "Боевые зоны", "Заметки"].concat(notebook.entries.map(e => e.category).filter((v, i, a) => v
                                                                                                           && a.indexOf(
                                                                                                               v) === i))
        }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: notebook.width < 800 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 18
        rowSpacing: 16
        Repeater {
            model: notebook.selectedRows
            Card {
                required property var modelData
                Layout.minimumHeight: 224
                Layout.fillWidth: true
                RowLayout {
                    Layout.fillWidth: true
                    Badge {
                        text: modelData.category || "Заметки"
                    }
                    Item {
                        Layout.fillWidth: true
                    }
                    MarvinButton {
                        glyph: "note-pencil"
                        hint: "Изменить запись · R2"
                        enabled: false
                        variant: "ghost"
                    }
                    MarvinButton {
                        glyph: "archive"
                        hint: "Архивировать · R2"
                        enabled: false
                        variant: "ghost"
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.title
                    size: 18
                    strong: true
                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.detail
                    color: Theme.muted
                }
                Txt {
                    Layout.fillWidth: true
                    text: modelData.foot || ""
                    size: 13
                    color: Theme.muted
                }
            }
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: !notebook.selectedRows.length
        message: notebook.entries.length ? "Записей по выбранному фильтру нет." : "Хранилище справочника · R2"
    }
}
