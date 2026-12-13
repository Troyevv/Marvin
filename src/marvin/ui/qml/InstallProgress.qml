import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: progress
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinimizeButtonHint
    title: "Обновление Marvin"
    width: Math.min(620, Math.max(300, Screen.desktopAvailableWidth - 24))
    height: Math.min(body.implicitHeight + header.height + 34, Math.max(220, Screen.desktopAvailableHeight - 24))
    color: "transparent"
    readonly property bool narrow: width < 510
    readonly property bool compact: width < 410
    readonly property bool showing: visible && visibility !== Window.Minimized
    readonly property string phase: panel.stage
    readonly property bool rollback: phase === "recovery" || phase === "restored"
    readonly property int group: ["waiting", "copy"].includes(phase) ? 0 :
        ["apply", "migrate", "switch"].includes(phase) ? 1 : 2
    readonly property color accent: rollback ? Theme.amber : Theme.blue
    readonly property string interrupted: ({
        copy: "подготовка профиля", apply: "установка пакета",
        switch: "переключение профиля", probe: "проверка запуска", commit: "завершение установки"
    })[panel.release.interrupted] || ""
    readonly property var description: ({
        waiting: ["Завершаем рабочий Marvin", "Ждём подтверждения завершения текущих задач и закрытия программы.", "Затем сохраним рабочую копию профиля."],
        copy: ["Сохраняем профиль", "Готовим копию для переноса данных и локального возврата.", "Затем установим проверенный пакет."],
        apply: ["Устанавливаем новую версию", "Применяем проверенный пакет. Продолжительность этапа пока неизвестна.", "Затем проверим запуск установленной версии."],
        migrate: ["Обновляем хранилища", "Переносим данные и проверяем их в рабочей копии профиля.", "Затем подключим подготовленный профиль."],
        switch: ["Переключаем профиль", "Подключаем проверенную копию данных. Исходный профиль сохранён.", "Затем проверим запуск установленной версии."],
        probe: ["Проверяем запуск", "Ждём подтверждения от новой версии и проверяем хранилища.", "Затем проверим модули и подключения."],
        commit: ["Завершаем установку", "Запуск проверен. Сохраняем результат обновления.", "Затем откроем обновлённый Marvin."],
        returning: ["Пакет установлен", "Запускаем основные функции Marvin.", "Затем откроется панель с результатом обновления."],
        recovery: ["Восстанавливаем предыдущую версию", panel.previousStage === "probe"
            ? "Кандидат не подтвердил запуск. Возвращаем файлы и исходный профиль."
            : "Проверяем файлы установки и возвращаем исходный профиль.", "Затем проверим открытие предыдущей версии."],
        restored: ["Открываем предыдущую версию", "Возврат файлов завершён. Запускаем Marvin с исходным профилем.", "Результат появится в центре управления."]
    })[phase] || ["Проверяем состояние после перезапуска", "Сверяем установленные файлы и профиль.", "Дождитесь проверки перед повторным запуском."]
    onClosing: function(event) {
        if (!panel.mayClose()) {
            event.accepted = false
            showMinimized()
        }
    }
    Shortcut { sequence: "Escape"; onActivated: progress.showMinimized() }
    background: Rectangle { radius: 9; color: Theme.bg; border.color: Theme.border }

    Rectangle {
        id: header
        x: 1; y: 1; width: parent.width - 2
        height: progress.compact ? 79 : 46
        color: Theme.raised; topLeftRadius: 8; topRightRadius: 8
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.OpenHandCursor
            onPressed: progress.startSystemMove()
        }
        Txt {
            x: 14; y: progress.compact ? 7 : (parent.height-height)/2
            text: progress.title; size: 16; strong: true
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 9
            y: progress.compact ? 39 : 7
            MarvinButton { text: "Свернуть"; implicitHeight: 32; typeSize: 16; onClicked: progress.showMinimized() }
            MarvinButton { text: "Закрыть окно"; implicitHeight: 32; typeSize: 16; onClicked: progress.close() }
        }
    }
    Flickable {
        id: viewport
        anchors { top: header.bottom; bottom: parent.bottom; left: parent.left; right: parent.right; margins: 1 }
        clip: true
        contentWidth: width; contentHeight: body.implicitHeight + 32
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        ColumnLayout {
            id: body
            x: 16; y: 16; width: viewport.width - 32; spacing: 14
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height
                spacing: 16
                Column {
                    Txt { text: "Установлено"; size: 14; color: Theme.muted }
                    Txt { text: panel.release.current || "—"; strong: true; size: 18 }
                }
                Txt { text: "→"; color: Theme.muted; height: 42 }
                Column {
                    Txt { text: "Целевая версия"; size: 14; color: Theme.muted }
                    Txt { text: panel.release.target || "—"; strong: true; size: 18 }
                }
                Item {
                    width: channel.implicitWidth + 16; height: 42
                    Rectangle {
                        width: parent.width; height: 26; anchors.verticalCenter: parent.verticalCenter
                        radius: 5; color: Theme.surface; border.color: Theme.border
                        Txt { id: channel; anchors.centerIn: parent; size: 14; strong: true; text: panel.release.channel || "—" }
                    }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 7
                visible: !progress.rollback
                Repeater {
                    model: ["Подготовка профиля", "Установка пакета", "Проверка запуска"]
                    RowLayout {
                        required property int index
                        required property string modelData
                        readonly property bool active: index === progress.group
                        readonly property bool past: index < progress.group
                        readonly property color ink: past ? Theme.green : active ? Theme.blue : Theme.muted
                        spacing: 10
                        Txt { Layout.preferredWidth: 18; horizontalAlignment: Text.AlignHCenter
                            text: parent.past ? "✓" : parent.active ? "●" : "○"; size: 14; color: parent.ink }
                        Txt { text: parent.modelData; size: 15; strong: parent.active; color: parent.ink
                            Accessible.name: text + (parent.active ? ", текущий этап" : parent.past ? ", завершено" : ", впереди") }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; implicitHeight: status.implicitHeight + 28
                radius: 7; color: Theme.surface; border.color: Theme.border
                Rectangle { width: 3; height: parent.height - 6; y: 3; radius: 2; color: progress.accent }
                ColumnLayout {
                    id: status
                    x: 18; y: 14; width: parent.width - 36; spacing: 7
                    GridLayout {
                        columns: progress.narrow || progress.rollback || headline.implicitWidth + elapsed.implicitWidth + 12 > status.width ? 1 : 2
                        Layout.fillWidth: true; rowSpacing: 8
                        Txt {
                            id: headline
                            Layout.fillWidth: true; size: 23; strong: true
                            text: progress.description[0]; color: progress.accent
                        }
                        Txt {
                            id: elapsed
                            property int seconds: panel.elapsed()
                            text: "На этапе " + seconds + " с"; color: Theme.muted; size: 14
                            Timer {
                                running: progress.showing; interval: 1000; repeat: true; triggeredOnStart: true
                                onTriggered: elapsed.seconds = panel.elapsed()
                            }
                            Connections { target: panel; function onChanged() { elapsed.seconds = panel.elapsed() } }
                        }
                    }
                    Txt {
                        Layout.fillWidth: true; visible: !!progress.interrupted && ["recovery", "commit"].includes(progress.phase)
                        text: "Проверяем состояние после перезапуска. Последний этап по журналу — " + progress.interrupted + "."
                    }
                    Txt { Layout.fillWidth: true; size: 16; text: progress.description[1] }
                    Rectangle {
                        Layout.fillWidth: true; Layout.topMargin: 5; implicitHeight: 10
                        color: Theme.raised; radius: 4
                        Rectangle {
                            id: activity
                            width: parent.width * .306; height: parent.height; radius: 3
                            color: progress.accent
                            x: (parent.width - width) * position
                            property real position: .5
                            SequentialAnimation on position {
                                running: progress.showing && panel.preferences.animations
                                loops: Animation.Infinite
                                NumberAnimation { from: 0; to: 1; duration: 1800; easing.type: Easing.InOutSine }
                                NumberAnimation { from: 1; to: 0; duration: 1800; easing.type: Easing.InOutSine }
                            }
                        }
                    }
                    Txt { Layout.fillWidth: true; size: 16; text: progress.description[2] }
                }
            }
            MarvinButton {
                id: details
                variant: "link"; checkable: true; typeSize: 16; text: (checked ? "▼  " : "▶  ") + "Технические сведения"
                onCheckedChanged: Qt.callLater(function() { viewport.contentY = checked ? Math.max(0, viewport.contentHeight - viewport.height) : 0 })
            }
            Txt {
                Layout.fillWidth: true; visible: details.checked; size: 14
                text: "Канал  " + (panel.release.channel || "—") + "\nВерсии  " + (panel.release.current || "—")
                    + "  →  " + (panel.release.target || "—") + "\nПоследний этап  " + progress.description[0]
            }
            Txt {
                Layout.fillWidth: true; size: 14; color: Theme.muted
                text: "Закрытие окна не прерывает операцию. Вернуться можно с панели задач или через «Восстановление Marvin» в меню «Пуск»."
            }
        }
    }
}
