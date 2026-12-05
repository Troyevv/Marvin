import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Window {
    id:entry
    objectName:"flightEntryWindow"
    title:Theme.profile.toUpperCase()+" · Открыть Command"
    flags:Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
    transientParent:null
    color:"transparent"
    visible:false
    property real contentScale:1
    property real availableWidth:460
    property real availableHeight:60
    property bool nativePressed:false
    property bool nativeHovered:false
    property bool nativeInput:false
    property bool compact:false
    width:Math.min(availableWidth,(compact?142:184)*contentScale)
    height:Math.min(availableHeight,40*contentScale)
    Item {
        width:entry.width/entry.contentScale;height:entry.height/entry.contentScale
        scale:entry.contentScale;transformOrigin:Item.TopLeft
        FlightFrame { anchors.fill:parent;cut:7;lit:entry.nativeHovered || pointer.containsMouse;selected:entry.nativePressed || pointer.pressed }
        RowLayout {
            anchors.centerIn:parent;spacing:9
            Glyph { symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:19;Layout.preferredHeight:19 }
            Txt { text:entry.compact?Theme.profile.toUpperCase():"COMMAND";size:13;strong:true;font.letterSpacing:1.1;color:FlightTheme.bright }
            Glyph { symbol:"corners-out";color:FlightTheme.ink;Layout.preferredWidth:16;Layout.preferredHeight:16 }
        }
        MouseArea {
            id:pointer;anchors.fill:parent;enabled:!entry.nativeInput
            hoverEnabled:true;cursorShape:Qt.PointingHandCursor;preventStealing:true
            onPressed:panel.beginFlightOpen()
            onReleased:mouse=>panel.endFlightOpen(mouse.x>=0 && mouse.y>=0 && mouse.x<width && mouse.y<height)
            onCanceled:panel.cancelFlightOpen()
        }
        Accessible.role:Accessible.Button
        Accessible.name:"Открыть "+Theme.profile.toUpperCase()+" Command"
        Accessible.onPressAction:panel.openFlightCommand()
    }
}
