import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: access
    property bool initiative: false
    readonly property var policy: panel.dot.initiative?.policy || ({})
    readonly property var rights: panel.grants.filter(g => g.owner === "steam" &&
        (!initiative || ["steam_wishlist_read", "steam_news_read"].includes(g.name)))
    readonly property string activeRights: rights.filter(g => g.enabled).map(g => g.name).join(",")
    onActiveRightsChanged: if (visible && ready) panel.dotAction("read", shell.selectedBriefing, {})
    property bool ready: false
    Component.onCompleted: ready = true
    spacing: 8

    Txt {
        Layout.fillWidth: true
        strong: true
        text: "Чтение Steam для Dot и клиентов MCP"
    }
    Txt {
        Layout.fillWidth: true
        color: Theme.muted
        text: !access.rights.length ? "Модуль Steam недоступен." :
            "Разрешения общие для всех клиентов MCP. Выберите срок для каждого раздела. Изменения действуют сразу."
    }
    Repeater {
        model: access.visible ? access.rights.map(g => g.name) : []
        GrantRow {
            required property string modelData
            Layout.fillWidth: true
            grantName: modelData
        }
    }
    Txt {
        Layout.fillWidth: true
        visible: access.rights.some(g => g.scope === "always" && !g.enabled)
        color: Theme.amber
        text: "Сохранённые разрешения сейчас не действуют. Проверьте состояние модуля и доступа."
    }
    Txt {
        Layout.fillWidth: true
        color: Theme.muted
        text: !access.initiative ? "Для выбранных игр достаточно доступа к новостям. Для игр из библиотеки или желаемого разрешите также чтение нужного списка. Для цен нужно чтение желаемого." :
            "Цены и релизы зависят от желаемого, публикации — от новостей. Нужны подписка Dot и тема «Игры»." +
            (access.policy.level === "important" ? " Отметьте «Игры» как важную тему." : "")
    }
}
