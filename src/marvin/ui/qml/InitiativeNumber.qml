import QtQuick
import QtQuick.Layouts

DotNumber {
    id: input
    required property string format
    Layout.preferredWidth: format === "duration" ? 162 : 128
    stepSize: format === "duration" && value >= 60 ? 60 : 1
    validator: RegularExpressionValidator {
        regularExpression: input.format === "clock" ? /(?:[01]?\d|2[0-3])(?::00)?/ :
            input.format === "duration" ? /\s*(?=\d)(?:\d+\s*(?:ч|h)\s*)?(?:\d+\s*(?:мин|min)\s*)?(?:\d+\s*(?:с|s))?\s*/ : /\d+/
    }
    textFromValue: function(n, locale) {
        if (format === "clock") return String(n).padStart(2,"0") + ":00"
        if (format !== "duration") return String(n)
        let parts = []
        if (n >= 3600) parts.push(Math.floor(n / 3600) + qsTranslate("InitiativeNumber", " h"))
        if (n % 3600 >= 60) parts.push(Math.floor(n % 3600 / 60) + qsTranslate("InitiativeNumber", " min"))
        if (n % 60 || !parts.length) parts.push(n % 60 + qsTranslate("InitiativeNumber", " s"))
        return parts.join(" ")
    }
    valueFromText: function(text, locale) {
        if (format !== "duration") return parseInt(text, 10)
        const values = text.match(/(\d+)\s*(ч|мин|с|h|min|s)/g) || []
        return values.reduce((n, part) => n + parseInt(part, 10) * (part.endsWith(qsTranslate("InitiativeNumber", "h")) ? 3600 : part.endsWith(qsTranslate("InitiativeNumber", "min")) ? 60 : 1), 0)
    }
    Component.onCompleted: contentItem.inputMethodHints = Qt.ImhNone
}
