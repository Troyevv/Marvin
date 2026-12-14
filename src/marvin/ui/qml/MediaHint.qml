import QtQuick
import QtQuick.Controls.Basic
import "."

// Do not instantiate an overlay for every idle button or ranking row.
Loader {
    id:slot
    required property string message
    required property bool requested
    anchors.fill:parent
    active:visible && requested && !!message
    sourceComponent:ToolTip {
        parent:slot
        visible:true
        delay:180
        margins:8;padding:9
        width:Math.max(1,Math.min(352,(slot.Window.window?.width||352)-16,label.implicitWidth+2*padding))
        height:Math.min((slot.Window.window?.height||220)-16,label.implicitHeight+2*padding)
        background:Rectangle { color:Theme.surface;border.color:Theme.border;radius:10 }
        contentItem:MediaText {
            id:label
            text:slot.message;px:14
            wrapMode:Text.Wrap;maximumLineCount:8
        }
    }
}
