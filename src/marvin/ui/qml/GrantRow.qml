import QtQuick
import QtQuick.Layouts

SettingRow {
    required property string grantName
    readonly property var permission: panel.grants.find(item => item.name === grantName) || ({})
    title: permission.title || grantName
    description: permission.available ? "На текущий сеанс" : "Модуль выключен"
    Switcher {
        objectName: "grant-" + grantName
        label: permission.title || grantName
        checked: !!permission.enabled
        enabled: !!permission.available
        onClicked: panel.grant(grantName, !permission.enabled)
    }
}
