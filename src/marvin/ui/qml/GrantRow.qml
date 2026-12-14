import QtQuick
import QtQuick.Layouts

SettingRow {
    required property string grantName
    readonly property var permission: panel.grants.find(item => item.name === grantName) || ({})
    title: permission.title || grantName
    description: permission.available ? "" : qsTranslate("GrantRow", "Module disabled")
    MarvinButton {
        visible: !permission.available && permission.scope === "always"
        text: qsTranslate("GrantRow", "Revoke")
        variant: "danger"
        onClicked: panel.grantPolicy(grantName, "denied")
    }
    Choice {
        id: policy
        objectName: "grant-" + grantName
        Accessible.name: permission.title || grantName
        model: [qsTranslate("GrantRow", "Denied"), qsTranslate("GrantRow", "Until exit"), qsTranslate("GrantRow", "Always")]
        readonly property var scopes: ["denied", "session", "always"]
        currentIndex: Math.max(0, scopes.indexOf(permission.scope))
        enabled: !!permission.available
        onActivated: index => {
            panel.grantPolicy(grantName, scopes[index]);
            currentIndex = Qt.binding(() => Math.max(0, scopes.indexOf(permission.scope)));
        }
    }
}
