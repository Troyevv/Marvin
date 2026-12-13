import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: win
    visible: true
    readonly property bool shortWindow: !compact && height < 530
    property bool expanded: false
    readonly property bool compact: !!panel.current && !expanded
    flags: Qt.Window | (compact ? Qt.WindowStaysOnTopHint : 0)
    width: 740
    height: 550
    onCompactChanged: Qt.callLater(function() {
        win.width = win.compact ? 440 : 740
        win.height = win.compact ? 142 : 550
    })
    minimumWidth: compact ? 400 : 540
    minimumHeight: compact ? 120 : 450
    color: Theme.bg
    title: panel.current || "Marvin · Приёмка pull request"
    property var selected: panel.builds[choice.currentIndex] || null
    property string confirmed: ""
    onSelectedChanged: confirmed = ""
    onClosing: function(event) {
        if (panel.active) {
            event.accepted = false
            panel.restore()
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: win.compact || win.shortWindow ? 14 : 24
        spacing: win.shortWindow ? 5 : 12
        Txt { Layout.fillWidth: true; text: panel.current || "Приёмка pull request"; strong: true; size: 22; color: Theme.blue }
        RowLayout {
            visible: !win.compact
            Layout.fillWidth: true
            Choice {
                objectName: "prChoice"
                id: choice
                Layout.fillWidth: true
                Accessible.name: "Pull request или сохранённая сборка"
                model: panel.builds.map(row => "#" + row.pr + (row.cached ? " · кеш " + row.build.revision.slice(0, 9) : "") + " · " + row.title)
                enabled: !panel.busy && !panel.complete
            }
            MarvinButton {
                text: "Обновить"; glyph: "arrows-clockwise"
                enabled: !panel.busy && !panel.complete
                onClicked: panel.refresh()
            }
        }
        Card {
            Layout.fillWidth: true
            spacing: 6
            visible: !!win.selected && !win.compact
            Txt { Layout.fillWidth: true; strong: true; maximumLineCount: win.shortWindow ? 1 : 2; elide: Text.ElideRight; text: win.selected?.title || "" }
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
            visible: !win.compact
            text: "Сборка получит временную копию профиля с разрешениями. Dot Events и ручные запросы недоступны. Пока идёт проверка, рабочие подписки могут истечь. Для старых сборок доступен только локальный режим."
        }
        Txt { Layout.fillWidth: true; visible: !win.compact; text: panel.status; color: Theme.muted; Accessible.role: Accessible.StaticText }
        Item { Layout.fillHeight: true }
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            MarvinButton {
                objectName: "confirmPr"
                visible: !panel.complete && !win.compact
                enabled: !!win.selected?.canLaunch && !panel.busy
                variant: "primary"
                text: win.confirmed ? "Подтвердить запуск " + win.confirmed.slice(0, 9) : win.selected?.cached && !win.selected.ready ? "Запустить из кеша…" : "Запустить эту сборку…"
                onClicked: {
                    if (win.confirmed === win.selected.build.revision) {
                        win.confirmed = ""
                        panel.accept(choice.currentIndex)
                    } else win.confirmed = win.selected.build.revision
                }
            }
            MarvinButton {
                objectName: "returnProduct"
                visible: panel.active
                text: "Вернуться к рабочей версии"
                onClicked: panel.restore()
            }
            MarvinButton {
                visible: !!panel.current
                text: win.compact ? "Выбрать PR…" : "Свернуть"
                onClicked: win.expanded = !win.expanded
            }
            MarvinButton {
                visible: panel.hasReport && !win.compact
                text: "Отчёт приёмки"
                onClicked: panel.report()
            }
        }
    }
}
