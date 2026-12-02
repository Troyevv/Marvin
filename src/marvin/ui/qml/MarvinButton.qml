import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Button {
    id: control
    property string glyph: ""
    property string variant: "normal"
    property string hint: ""
    property int typeSize: 15
    property bool selected: false
    property color ink: variant === "primary" ? "#111a32" : variant === "danger" ? Theme.danger : selected || variant
                                                                                   === "link" ? Theme.blue : Theme.text
    implicitHeight: variant === "link" ? 29 : 37
    implicitWidth: contentItem.implicitWidth + (variant === "link" ? 6 : 24)
    horizontalPadding: variant === "link" ? 3 : 12
    hoverEnabled: true
    scale: down ? 0.975 : 1
    Behavior on scale { NumberAnimation { duration: Theme.motion(control); easing.type: Theme.easing } }
    Accessible.name: text || hint
    opacity: enabled ? 1 : 0.5
    contentItem: RowLayout {
        spacing: control.glyph && control.text ? 8 : 0
        Item {
            Layout.fillWidth: true
        }
        Glyph {
            visible: !!control.glyph
            symbol: control.glyph
            color: control.ink
            Layout.preferredWidth: 18
            Layout.preferredHeight: 18
        }
        Txt {
            visible: !!control.text
            text: control.text
            size: control.typeSize
            color: control.ink
            wrapMode: Text.NoWrap
        }
        Item {
            Layout.fillWidth: true
        }
    }
    background: Rectangle {
        radius: 7
        color: control.variant === "primary" ? (control.hovered ? Qt.lighter(Theme.blue,1.09) : Theme.blue) : control.down ? "#353b49" :
                                                                                                           control.hovered
                                                                                                           ? "#2c3039" :
                                                                                                             control.selected
                                                                                                             ? "#242a38" :
                                                                                                               ["ghost", "link"].includes(
                                                                                                                   control.variant)
                                                                                                               ? "transparent" :
                                                                                                                 control.variant
                                                                                                                 === "danger"
                                                                                                                 ? "#38262b" :
                                                                                                                   Theme.raised
        border.width: control.visualFocus || !["ghost", "link"].includes(control.variant) ? 1 : 0
        border.color: control.visualFocus ? Theme.blue : control.variant === "primary" ? Theme.blue : "#353942"
        Behavior on color {
            ColorAnimation {
                duration: Theme.motion(control); easing.type: Theme.easing
            }
        }
    }
    ToolTip.visible: hovered && hint.length > 0
    ToolTip.text: hint
    ToolTip.delay: 500
}
