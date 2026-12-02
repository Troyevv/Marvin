import QtQuick

Translate {
    required property real exposure
    readonly property real distance: panel.preferences.animations ? 10 * (1 - exposure) : 0
    x: ((panel.preferences.anchor % 3) - 1) * distance
    y: (Math.floor(panel.preferences.anchor / 3) - 1) * distance
}
