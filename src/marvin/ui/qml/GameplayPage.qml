import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: page
    objectName: "gameplayPage"
    spacing: 14
    readonly property var view: panel.gameplayView || ({})
    property int section: 0
    Component.onCompleted: panel.watchGameplay(true)
    Component.onDestruction: panel.watchGameplay(false)
    SectionTitle {
        Layout.fillWidth: true; title: view.system || "Полёт"; glyph: "edgpt-emblem"
        subtitle: !view.commander ? "Ожидаем наблюдения командира" :
                  view.commander + "   ·   " + (view.fresh ? "Текущий сеанс" : "Последние наблюдения")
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
        Txt { text: "Длительность показа"; strong: true }
        RowLayout { Repeater { model: [3,5,10]; MarvinButton { required property int modelData; text: modelData + " с"
            selected: panel.preferences.gameplaySeconds === modelData; onClicked: panel.preference("gameplaySeconds", modelData) } } }
        Txt { text: "Положение на экране"; strong: true }
        GridLayout { columns: 3; columnSpacing: 4; rowSpacing: 4
            Repeater { model: ["↖","↑","↗","←","●","→","↙","↓","↘"]
                MarvinButton { required property int index; required property string modelData; text: modelData
                    Accessible.name: ["Слева сверху","Сверху","Справа сверху","Слева","В центре","Справа","Слева снизу","Снизу","Справа снизу"][index]
                    selected: panel.preferences.gameplayAnchor === index; onClicked: panel.preference("gameplayAnchor", index) }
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
