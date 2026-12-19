import QtQuick
import QtQuick.Layouts

Txt {
    // The approved grid uses the 2288/2048 em line box of Liberation Sans.
    // Keep Segoe UI and Bahnschrift glyphs at their native pixel sizes on
    // Windows, but reserve the same vertical space for each line in layouts.
    readonly property int lineBox: Math.ceil(size * 2288 / 2048)
    Layout.preferredHeight: lineBox * Math.max(1, lineCount)
}
