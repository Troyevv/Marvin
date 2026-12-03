import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

Button {
    id: control
    property bool spinning: false
    property string glyph: ""
    property string variant: "normal"
    property string hint: ""
    property int typeSize: 15
    property bool selected: false
    property var count: null
    property color ink: variant === "primary" ? "#111a32" : variant === "danger" ? Theme.danger : selected || variant
                                                                                   === "link" ? Theme.blue : Theme.text
    implicitHeight: variant === "link" ? 29 : 37
    implicitWidth: contentItem.implicitWidth + (variant === "link" ? 6 : 24)
    horizontalPadding: variant === "link" ? 3 : 12
    hoverEnabled: true
    scale: down ? 0.975 : 1
    Behavior on scale { NumberAnimation { duration: Theme.motion(control); easing.type: Theme.easing } }
    Accessible.name: (text || hint) + (count != null ? ", " + count : "")
    opacity: enabled ? 1 : 0.5
    contentItem: RowLayout {
        spacing: control.glyph && control.text ? 8 : 0
        Item {
            Layout.fillWidth: true
        }
        Glyph {
            visible: !!control.glyph
            RotationAnimator on rotation {
                running: control.spinning && Theme.motion(control, true) > 0
                from: 0; to: 360; duration: 850; loops: Animation.Infinite
            }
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
        Loader {
            active: control.count != null
            visible: active
            Layout.leftMargin: 5
            sourceComponent: Badge { text: String(control.count ?? ""); ink: control.variant === "primary" ? control.ink : control.selected ? Theme.blue : Theme.muted }
        }
        Item {
            Layout.fillWidth: true
        }
    }
    background: Rectangle {
        radius: 7
        color: {
            if (control.variant === "primary") return control.hovered ? Qt.lighter(Theme.blue, 1.09) : Theme.blue;
            if (control.down) return Theme.pressed;
            if (control.hovered) return Theme.hover;
            if (control.selected) return Theme.selected;
            if (control.variant === "danger") return "#38262b";
            return ["ghost", "link"].includes(control.variant) ? "transparent" : Theme.raised;
        }
        border.width: control.visualFocus || !["ghost", "link"].includes(control.variant) ? 1 : 0
        border.color: control.visualFocus ? Theme.blue : control.variant === "primary" ? Theme.blue : Theme.border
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
