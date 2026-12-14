pragma Singleton
import QtQuick

QtObject {
    // COVAS Design System v1.0; the cold profile shares the accepted Theme tokens.
    readonly property bool warm: Theme.warm
    readonly property color ink: warm ? "#ff9d26" : Theme.blue
    readonly property color bright: warm ? "#ffd18a" : "#c9e8ff"
    readonly property color paper: warm ? "#fff1dd" : Theme.text
    readonly property color muted: warm ? "#c9ad8d" : Theme.muted
    readonly property color surface: warm ? "#1a1108" : Theme.bg
    readonly property color edge: warm ? "#86542a" : Theme.border
    readonly property color well: warm ? "#0c1015" : "#0a151f"
    readonly property color good: warm ? "#63dfa4" : Theme.green
    readonly property color caution: warm ? "#ffc43d" : Theme.amber
    readonly property color danger: warm ? "#ff4d40" : Theme.danger
    readonly property string digits: Qt.platform.os === "windows" ? "Bahnschrift" : Theme.family
    function number(value, unit) {
        return typeof value === "number" && Number.isFinite(value)
            ? value.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", Number.isInteger(value) ? 0 : 1) + (unit || "") : "—";
    }
    function tone(value) {
        return value === "danger" ? danger : value === "caution" ? caution : value === "success" ? good : ink;
    }
    function nodeState(node) {
        return node.current ? qsTranslate("FlightTheme", "You are here") : node.next ? qsTranslate("FlightTheme", "Next jump") : node.final ? qsTranslate("FlightTheme", "Destination system")
            : node.state === "visited" ? qsTranslate("FlightTheme", "Travelled") : node.state === "unconfirmed" ? qsTranslate("FlightTheme", "Progress unknown") : qsTranslate("FlightTheme", "Ahead");
    }
}
