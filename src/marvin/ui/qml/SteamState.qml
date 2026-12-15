import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

Card {
    id: stateCard
    property string section
    property string flag: ""
    property string emptyText: "Пока нет данных"
    property string target: ""
    readonly property var response: steam.dataSet[section]
    readonly property bool waiting: !!steam.pending[section]
    readonly property bool disabled: !!flag && !steam.profile[flag]
    readonly property bool empty: !response?.data || response.data.length === 0
    readonly property var issues: (response?.sources || []).filter(s => s.state !== "fresh" && s.state !== "disabled")
    visible: disabled || empty || issues.length > 0 || !!response?.error
    Layout.fillWidth: true
    pad: 12
    spacing: 6
    SteamTitle {
        size: 15
        text: stateCard.disabled ? "Источник отключён" : stateCard.waiting ? "Читаем данные…" : stateCard.response?.error ? "Не удалось получить данные" : !stateCard.empty ? "Доступна часть данных" : stateCard.response?.data ? stateCard.emptyText : "Нет подтверждённых данных"
    }
    SteamNote {
        text: stateCard.disabled ? "Выберите источник в настройках Steam." : stateCard.response?.error || (stateCard.issues.length ? S.status(stateCard.issues) : "")
        color: Theme.amber
    }
    Flow {
        Layout.fillWidth: true
        spacing: 8
        visible: !stateCard.waiting && (!stateCard.response?.data || stateCard.issues.length > 0)
        SteamButton {
            visible: !!stateCard.target && !stateCard.disabled
            text: "Обновить"
            enabled: !steam.busy
            onClicked: steam.sync(stateCard.target)
        }
        SteamButton {
            visible: !!stateCard.response?.error
            text: "Повторить"
            onClicked: steam.refresh()
        }
        SteamButton {
            text: "Настройки"
            variant: "link"
            onClicked: steam.go(6)
        }
    }
}
