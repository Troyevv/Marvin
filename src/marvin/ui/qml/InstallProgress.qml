import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ApplicationWindow {
    id: progress
    visible: true
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowDoesNotAcceptFocus
    title: "Обновление Marvin"
    width: 460; height: 190
    color: Theme.bg
    readonly property var description: ({
        waiting: ["power", "Завершение Marvin", "Ожидаем выхода предыдущей версии."],
        copy: ["copy", "Подготовка профиля", "Сохраняем рабочую копию данных."],
        apply: ["package", "Установка обновления", "Velopack применяет проверенный пакет."],
        migrate: ["database", "Обновление хранилищ", "Проверяем схемы и переносим данные в рабочей копии."],
        switch: ["arrows-clockwise", "Переключение профиля", "Подключаем подготовленные данные."],
        probe: ["shield-check", "Проверка запуска", "Ожидаем подтверждения новой версии."],
        commit: ["check-circle", "Завершение установки", "Сохраняем результат обновления."],
        recovery: ["clock-counter-clockwise", "Восстановление Marvin", "Возвращаем предыдущую версию и профиль."]
    })[panel.stage] || []
    Card {
        anchors.fill: parent; anchors.margins: 14
        RowLayout {
            Layout.fillWidth: true
            Tile { glyph: progress.description[0] || "package"; ink: panel.stage === "recovery" ? Theme.amber : Theme.blue }
            SectionTitle { Layout.fillWidth: true; title: progress.description[1] || ""; subtitle: progress.description[2] || "" }
        }
        BusyIndicator { running: progress.visible; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
    }
}
