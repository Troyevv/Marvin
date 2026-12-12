import QtQuick
import QtQuick.Layouts

SettingRow {
    required property string grantName
    readonly property var permission: panel.grants.find(item => item.name === grantName) || ({})
    title: permission.title || grantName
    property string hint: ""
    description: [!permission.available ? "Модуль выключен" :
                  permission.scope === "always" && !permission.enabled ? "Доступ приостановлен" : "",
                  hint].filter(Boolean).join(" · ")
    MarvinButton {
        visible: !permission.available && permission.scope === "always"
        text: "Отозвать"
        variant: "danger"
        onClicked: panel.grantPolicy(grantName, "denied")
    }
    Choice {
        id: policy
        objectName: "grant-" + grantName
        Accessible.name: permission.title || grantName
        model: ["Запрещено", "До выхода", "Постоянно"]
        readonly property var scopes: ["denied", "session", "always"]
        currentIndex: Math.max(0, scopes.indexOf(permission.scope))
        enabled: !!permission.available
        onActivated: index => {
            panel.grantPolicy(grantName, scopes[index]);
            currentIndex = Qt.binding(() => Math.max(0, scopes.indexOf(permission.scope)));
        }
    }
}
