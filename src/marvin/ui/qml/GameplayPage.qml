import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: page
    objectName: "gameplayPage"
    spacing: 14
    readonly property var view: panel.gameplayView || ({})
    property int section: 0
    Component.onCompleted: { panel.watchGameplay(true); section=panel.gameplayDetailSection; }
    Component.onDestruction: panel.watchGameplay(false)
    SectionTitle {
        Layout.fillWidth: true; title: view.system || "Полёт"; glyph: "edgpt-emblem"
        subtitle: !view.commander ? "Ожидаем наблюдения командира" :
                  view.commander + "   ·   " + (view.fresh ? "Текущий сеанс" : "Последние наблюдения")
    }
    MarvinButton {
        objectName: "openFlightCommand"
        text: "Открыть Command"; glyph: "corners-out"
        onClicked: panel.openFlightCommand()
    }
    Tabs {
        Layout.fillWidth: true; labels: ["Трекер", "Хронология", "Уведомления"]; selected: page.section
        onPick: index => page.section = index
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 0; spacing: 12
        SectionTitle { title: "Маршрут"; glyph: "crosshair" }
        Txt { Layout.fillWidth: true; visible: !!view.target; text: "Цель FSD · " + (view.target || ""); color: Theme.muted }
        GameplayCard { Layout.fillWidth: true; visible: !!view.route?.title; record: view.route || ({}) }
        Txt { visible: !view.route?.title; text: "Подтверждённого маршрута нет"; color: Theme.muted }
        SectionTitle { title: "Активные миссии"; glyph: "flag" }
        Repeater { model: view.missions || []; GameplayCard { required property var modelData; Layout.fillWidth: true; record: modelData } }
        Txt { visible: !(view.missions || []).length; text: "Нет наблюдаемых активных миссий"; color: Theme.muted }
        RowLayout {
            visible: !!view.more_missions || !!view.mission_offset
            MarvinButton { text: "Назад"; enabled: !!view.mission_offset; onClicked: panel.gameplayPage(-6, 0) }
            MarvinButton { text: "Далее"; enabled: !!view.more_missions; onClicked: panel.gameplayPage(6, 0) }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 1; spacing: 10
        Repeater {
            model: page.section === 1 ? view.history || [] : []
            ColumnLayout {
                required property var modelData; Layout.fillWidth: true; spacing: 3
                Txt { Layout.fillWidth: true; color: Theme.muted; size: 12
                    text: (modelData.source.source_time ? Qt.formatDateTime(new Date(modelData.source.source_time), "dd.MM.yyyy hh:mm:ss") : "Время неизвестно") + "   ·   " +
                          (modelData.live ? "Наблюдалось в игре" : "Архив") }
                GameplayCard { Layout.fillWidth: true; record: modelData }
            }
        }
        Txt { visible: !(view.history || []).length; text: "На этой странице нет игровых событий"; color: Theme.muted }
        RowLayout {
            visible: !!view.more_history || !!view.history_offset
            MarvinButton { text: "Новее"; enabled: !!view.history_offset; onClicked: panel.gameplayPage(0, -12) }
            MarvinButton { text: "Старее"; enabled: !!view.more_history; onClicked: panel.gameplayPage(0, 12) }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 2; spacing: 12
        FlightHotkeySetting { Layout.fillWidth: true }
        RowLayout {
            MarvinButton { text: panel.preferences.gameplayEnabled ? "Уведомления включены" : "Уведомления выключены"
                selected: panel.preferences.gameplayEnabled; onClicked: panel.preference("gameplayEnabled", !panel.preferences.gameplayEnabled) }
            MarvinButton { text: "Тихий режим"; selected: panel.preferences.gameplayQuiet
                onClicked: panel.preference("gameplayQuiet", !panel.preferences.gameplayQuiet) }
        }
        Txt { text: "Категории"; strong: true }
        Flow { Layout.fillWidth: true; spacing: 6
            Repeater { model: [["missions","Миссии"],["navigation","Навигация"],["warnings","Предупреждения"],["combat","Бой"],
                               ["inventory","Материалы"],["exploration","Исследования"],["station","Станции"],["commander","Командир"]]
                MarvinButton { required property var modelData; text: modelData[1]
                    selected: (panel.preferences.gameplayCategories || []).includes(modelData[0])
                    onClicked: panel.toggleGameplayCategory(modelData[0]) }
            }
        }
        Txt { text: "Длительность уведомления и показа после прыжка"; strong: true }
        RowLayout { Repeater { model: [3,5,10]; MarvinButton { required property int modelData; text: modelData + " с"
            selected: panel.preferences.gameplaySeconds === modelData; onClicked: panel.preference("gameplaySeconds", modelData) } } }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: "При построении или изменении маршрута HUD виден " +
                  (panel.preferences.gameplaySeconds * 1.4).toLocaleString(Qt.locale("ru_RU"), "g", 2) +
                  " с. Command остаётся открытым до закрытия."
        }
        Card {
            Layout.fillWidth: true; pad: 14
            SectionTitle { title: "Положение игрового HUD"; glyph: "desktop" }
            RowLayout {
                Layout.fillWidth: true; spacing: 14
                Rectangle {
                    id: preview; implicitWidth: 126; implicitHeight: 72; radius: 5
                    color: Theme.bg; border.color: Theme.border
                    readonly property int corner: panel.preferences.gameplayInherit ? panel.preferences.anchor : panel.preferences.gameplayAnchor
                    Tile { anchors.centerIn: parent; glyph: "rocket-launch"; implicitHeight: 28; implicitWidth: 28; opacity: .45 }
                    Rectangle { width: 32; height: 12; radius: 2; color: Theme.blue
                        x: 5 + (preview.width - width - 10)*(preview.corner % 3)/2
                        y: 5 + (preview.height - height - 10)*Math.floor(preview.corner/3)/2 }
                }
                Choice {
                    id: cornerChoice; Layout.fillWidth: true; objectName: "gameplayCorner"
                    readonly property var anchorsList: [-1,0,2,6,8]
                    model: ["Как у уведомлений Marvin","Слева сверху","Справа сверху","Слева снизу","Справа снизу"]
                    currentIndex: panel.preferences.gameplayInherit ? 0 : anchorsList.indexOf(panel.preferences.gameplayAnchor)
                    displayText: currentIndex < 0 ? "Сохранённая позиция" : model[Math.max(0,currentIndex)]
                    onActivated: index => panel.preference("gameplayCorner", anchorsList[index])
                }
            }
        }
        Txt { text: "Пороги предупреждений"; strong: true }
        Repeater { model: [["Топливо","gameplayFuel",1,10,1," т"],["Корпус","gameplayHull",10,90,5,"%"]]
            RowLayout { required property var modelData; Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: modelData[0] + "   " + panel.preferences[modelData[1]] + modelData[5] }
                MarvinButton { text: "−"; enabled: panel.preferences[modelData[1]] > modelData[2]; onClicked: panel.preference(modelData[1], Math.max(modelData[2],panel.preferences[modelData[1]] - modelData[4])) }
                MarvinButton { text: "+"; enabled: panel.preferences[modelData[1]] < modelData[3]; onClicked: panel.preference(modelData[1], Math.min(modelData[3],panel.preferences[modelData[1]] + modelData[4])) }
            }
        }
    }
}
