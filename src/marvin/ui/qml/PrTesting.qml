import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: win
    visible: true
    flags: Qt.Window
    width: 760
    height: 610
    minimumWidth: 540
    minimumHeight: 450
    color: Theme.bg
    title: "Marvin · Приёмка PR"
    property var selected: panel.builds[choice.currentIndex] || null
    property bool returning: false
    readonly property bool problem: !!panel.diagnostic
    onClosing: function(event) {
        if (panel.active) {
            event.accepted = false
            returning = false
            win.showMinimized()
        } else if (panel.canCancel) {
            panel.cancel()
        }
    }
    Connections {
        target: panel
        function onChanged() {
            if (panel.complete) {
                win.returning = false
                if (win.visibility === Window.Minimized) win.showNormal()
            }
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: win.width < 630 ? 14 : 22
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Txt {
                Layout.fillWidth: true
                text: "Приёмка PR"
                strong: true; size: 23; color: Theme.blue
            }
            MarvinButton {
                text: "Обновить сведения"; glyph: "arrows-clockwise"
                visible: !panel.complete && !win.returning && !panel.ready
                enabled: !panel.busy
                onClicked: panel.refresh()
            }
        }
        Card {
            visible: !!panel.current
            Layout.fillWidth: true
            pad: 14; spacing: 6
            Txt { Layout.fillWidth: true; text: panel.current; strong: true; color: Theme.blue }
            Txt {
                Layout.fillWidth: true
                text: win.returning ? "Тест завершится. Marvin откроет исходный профиль. Изменения из копии не переносятся."
                      : "Закрытие окна свернёт приёмку. Тест продолжится. Обновления основной версии доступны после возврата."
                color: Theme.muted
            }
        }
        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: scroll.availableWidth - 10
                spacing: 12
                Card {
                    visible: win.problem
                    Layout.fillWidth: true
                    pad: 15; spacing: 8
                    border.color: Theme.danger
                    Txt {
                        Layout.fillWidth: true
                        text: panel.unconfirmed ? "Возврат пока не подтверждён"
                              : panel.complete ? "Тест завершён" : "Не удалось подготовить сборку"
                        strong: true; size: 18; color: Theme.danger
                    }
                    Txt { Layout.fillWidth: true; text: panel.status; Accessible.role: Accessible.StaticText }
                    UpdateDiagnostic { report: panel.diagnostic; accessibleTitle: "Диагностика приёмки PR" }
                }
                Choice {
                    objectName: "prChoice"
                    id: choice
                    Layout.fillWidth: true
                    visible: !panel.complete && !win.returning && count > 0
                    Accessible.name: "Pull request или сохранённая сборка"
                    model: panel.builds.map(row => "#" + row.pr + (row.cached ? " · кеш " + row.build.revision.slice(0, 9) : "") + " · " + row.title)
                    enabled: !panel.busy && !panel.ready
                }
                Card {
                    visible: !!win.selected && !panel.complete && !win.returning
                    Layout.fillWidth: true
                    pad: 16; spacing: 6
                    Txt { Layout.fillWidth: true; strong: true; size: 17; text: win.selected?.title || "" }
                    Txt {
                        Layout.fillWidth: true
                        visible: !!win.selected?.build
                        text: (win.selected?.build?.name || "").split("-Windows")[0].replace("Marvin-v", "")
                        color: Theme.blue
                    }
                    Txt { Layout.fillWidth: true; text: "Head   " + (win.selected?.head || "—"); color: Theme.muted }
                    Txt { Layout.fillWidth: true; text: "Merge   " + (win.selected?.merge || "—"); color: Theme.muted }
                    Txt {
                        Layout.fillWidth: true
                        objectName: "prBuildStatus"
                        text: win.selected ? win.selected.reason + (win.selected.build
                              ? (win.selected.build.revision === win.selected.head ? " · head · " : " · merge · ")
                              + Theme.observationTime(win.selected.build.date) : "") : ""
                        color: win.selected?.ready ? Theme.green : Theme.amber
                    }
                    MarvinButton {
                        text: "Изменения на GitHub"; variant: "link"; glyph: "arrow-square-out"
                        onClicked: Qt.openUrlExternally("https://github.com/Troyevv/Marvin/pull/" + win.selected.pr + "/files")
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: !panel.complete && !win.returning && !!win.selected
                    text: "Сборка получит временную копию профиля с разрешениями. Dot Events и ручные запросы недоступны. Рабочие подписки могут истечь. Для старых сборок доступен только локальный режим."
                    color: Theme.muted
                }
                Card {
                    visible: !!win.selected && !panel.complete && !win.returning
                    Layout.fillWidth: true
                    pad: 16; spacing: 8
                    Txt { Layout.fillWidth: true; text: "Что проверить"; strong: true; size: 17 }
                    Txt {
                        objectName: "prChecklistPreview"
                        Layout.fillWidth: true
                        text: !win.selected ? "" : !win.selected.checklist
                              ? "Для этой сборки нет сохранённого чек-листа."
                              : win.selected.checklist.length
                                ? "•  " + win.selected.checklist.join("\n•  ")
                                : "В описании PR нет пунктов для пользовательской приёмки."
                        color: win.selected?.checklist?.length ? Theme.text : Theme.muted
                    }
                }
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !!panel.caution
            text: panel.caution; color: Theme.amber
        }
        Txt {
            Layout.fillWidth: true
            visible: !win.returning && (!win.problem || panel.busy) && !!panel.status && panel.status !== panel.current
            text: panel.status
            strong: panel.ready || panel.complete
            color: panel.ready || panel.complete && !panel.unconfirmed ? Theme.green : Theme.text
            Accessible.role: Accessible.StaticText
        }
        RowLayout {
            visible: panel.canCancel && panel.length > 0
            Layout.fillWidth: true
            Rectangle {
                Layout.fillWidth: true
                height: 6; radius: 3; color: Theme.raised
                Rectangle { height: parent.height; radius: 3; color: Theme.blue; width: panel.length ? parent.width * panel.downloaded / panel.length : 0 }
            }
            Txt { text: (panel.downloaded/1048576).toFixed(1) + " из " + (panel.length/1048576).toFixed(1) + " МиБ" }
        }
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            MarvinButton {
                objectName: "confirmPr"
                visible: !panel.complete && !win.returning && !panel.canCancel
                enabled: !!win.selected?.canLaunch && !panel.busy
                variant: "primary"
                text: panel.ready ? "Запустить PR #" + win.selected?.pr
                      : win.selected?.cached && !win.selected.ready ? "Подготовить из кеша" : "Подготовить сборку"
                onClicked: panel.ready ? panel.confirm() : panel.accept(choice.currentIndex)
            }
            MarvinButton {
                objectName: "cancelPr"
                visible: panel.canCancel || panel.ready && !panel.busy
                text: panel.canCancel ? "Отменить подготовку" : "Отменить запуск"
                onClicked: panel.cancel()
            }
            MarvinButton {
                objectName: "returnProduct"
                visible: !!panel.current && !panel.ready
                enabled: !panel.busy
                text: win.returning ? "Подтвердить возврат" : "Вернуться к основной версии…"
                variant: win.returning ? "primary" : "normal"
                onClicked: {
                    if (win.returning) {
                        win.returning = false
                        panel.restore()
                    } else win.returning = true
                }
            }
            MarvinButton {
                visible: win.returning
                text: "Продолжить тест"
                onClicked: win.returning = false
            }
            MarvinButton {
                visible: panel.unconfirmed
                enabled: !panel.busy
                text: "Проверить возврат через ярлык"
                variant: "primary"
                onClicked: panel.retryReturn()
            }
            MarvinButton {
                visible: panel.hasReport && !win.returning
                text: "Отчёт приёмки"
                onClicked: panel.report()
            }
            MarvinButton { visible: panel.complete; text: "Закрыть"; onClicked: win.close() }
        }
    }
}
