import QtQuick
import QtQuick.Layouts

RowLayout {
    property int titleSize: 19
    property string title
    property var count: null
    property string glyph
    property string subtitle: ""
    property color ink: Theme.blue
    spacing: 10
    Glyph {
        symbol: glyph
        visible: !!glyph
        color: ink
        Layout.preferredWidth: 22
        Layout.preferredHeight: 22
    }
    ColumnLayout {
        Layout.fillWidth: count == null
        spacing: 3
        Txt {
            text: title
            size: titleSize
            strong: true
            Layout.fillWidth: true
        }
        Txt {
            visible: !!subtitle
            text: subtitle
            size: 14
            color: Theme.muted
            Layout.fillWidth: true
        }
    }
    Badge {
        visible: count != null
        text: String(count ?? "")
        ink: count > 0 ? Theme.blue : Theme.muted
    }
    Item { visible: count != null; Layout.fillWidth: true }
}
