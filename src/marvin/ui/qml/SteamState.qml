import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

Card {
    id: stateCard
    border.width: 0
    property string section
    property string flag: ""
    property string emptyText: "Пока нет данных"
    readonly property bool needsKey: issues.some(s => s.state === "invalid_credentials")
    readonly property bool restricted: issues.some(s => s.state === "privacy_limited")
    readonly property var response: steam.dataSet[section]
    readonly property bool waiting: !!steam.pending[section]
    readonly property bool disabled: !!flag && !steam.profile[flag]
    readonly property bool empty: !response?.data || response.data.length === 0
    readonly property var sources: (response?.sources || []).filter(s =>
        !(s.source === "steam_store" && steam.loadingGames && (steam.tasks.summary?.issues?.store || (s.state === "not_observed" && steam.profile.store))))
    readonly property var issues: sources.filter(s => s.state !== "fresh" && s.state !== "disabled")
    readonly property bool partial: !disabled && !empty && !response?.error
    color: partial ? Qt.alpha(Theme.amber, .075) : Theme.surface
    visible: disabled || empty || issues.length > 0 || !!response?.error
    Layout.fillWidth: true
    pad: partial ? 9 : 18
    spacing: 7
    SteamTitle {
        visible: !stateCard.partial
        size: 19
        text: stateCard.disabled ? "Источник отключён" : stateCard.waiting ? "Читаем данные…" : stateCard.response?.error ? "Не удалось получить данные" : stateCard.needsKey ? "Проверьте ключ Steam Web API" : stateCard.restricted ? "Доступ ограничен настройками приватности" : stateCard.response?.data ? stateCard.emptyText : "Нет подтверждённых данных"
    }
    GridLayout {
        Layout.fillWidth: true
        columns: steam.compact ? 1 : 2
        SteamNote {
            text: stateCard.disabled ? "Выберите источник в настройках Steam." : stateCard.response?.error || S.source(stateCard.sources)
            objectName: "steamSourceDetail"
            color: Theme.amber
        }
        Flow {
            Layout.fillWidth: true
            Layout.maximumWidth: 245
            spacing: 8
            visible: !stateCard.waiting && (!stateCard.response?.data || stateCard.issues.length > 0)
            SteamButton {
                visible: !!stateCard.response?.error
                text: "Повторить"
                onClicked: steam.refresh()
            }
            SteamButton {
                text: stateCard.needsKey ? "К настройкам ключа" : "Настройки"
                variant: stateCard.needsKey ? "primary" : "link"
                onClicked: steam.go(6)
            }
        }
    }
}
