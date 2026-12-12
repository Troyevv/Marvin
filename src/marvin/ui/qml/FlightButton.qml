import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Button {
    id: control
    property string glyph: ""
    property bool selected: false
    property string hint: ""
    property int typeSize: 14
    implicitWidth: contentItem.implicitWidth + 24
    implicitHeight: 36
    leftPadding: 12; rightPadding: 12
    hoverEnabled: true
    opacity: enabled ? 1 : .45
    Accessible.name: text || hint
    background: FlightFrame {
        cut: 7
        selected: control.selected
        focused: control.visualFocus
        lit: control.hovered || control.down
        fill: control.down ? Qt.tint(FlightTheme.surface, Qt.rgba(FlightTheme.ink.r,FlightTheme.ink.g,FlightTheme.ink.b,.20)) : FlightTheme.surface
    }
    contentItem: RowLayout {
        spacing: control.glyph && control.text ? 7 : 0
        Glyph { visible: !!control.glyph; symbol: control.glyph; color: control.selected ? FlightTheme.paper : FlightTheme.bright; Layout.preferredWidth:20; Layout.preferredHeight:20 }
        Txt { visible: !!control.text; text: control.text; size: control.typeSize; color: FlightTheme.paper
            wrapMode: Text.NoWrap; Layout.alignment: Qt.AlignCenter; font.weight: control.selected ? Font.DemiBold : Font.Normal }
    }
    ToolTip.visible: hovered && hint.length > 0
    ToolTip.text: hint
    ToolTip.delay: 500
}
