import QtQuick
import QtQuick.Controls.Basic

Flickable {
    id:tabs
    property var sections:[]
    property string selected:"navigation"
    property bool active:true
    implicitHeight:43
    contentWidth:rail.width;contentHeight:43
    clip:true;boundsBehavior:Flickable.StopAtBounds
    ScrollBar.horizontal:ScrollBar { policy:ScrollBar.AsNeeded }
    Row {
        id:rail;spacing:6;x:Math.max(0,(tabs.width-width)/2)
        Repeater {
            model:tabs.active?tabs.sections:[]
            FlightButton {
                required property var modelData
                objectName:"flightTab_"+modelData.key
                text:modelData.title;glyph:modelData.glyph;typeSize:15;implicitHeight:39
                onActiveFocusChanged:if(activeFocus) tabs.contentX=Math.max(0,Math.min(x,tabs.contentWidth-tabs.width))
                selected:tabs.selected===modelData.key
                onClicked:panel.selectFlightSection(modelData.key)
            }
        }
    }
}
