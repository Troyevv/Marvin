import QtQuick
import QtQuick.Controls.Basic

Flickable {
    id:tabs
    property var sections:[]
    property string selected:"navigation"
    property bool active:true
    implicitHeight:38
    contentWidth:rail.width;contentHeight:38
    clip:true;boundsBehavior:Flickable.StopAtBounds
    ScrollBar.horizontal:ScrollBar { policy:ScrollBar.AsNeeded }
    Row {
        id:rail;spacing:4
        Repeater {
            model:tabs.active?tabs.sections:[]
            FlightButton {
                required property var modelData
                objectName:"flightTab_"+modelData.key
                text:modelData.title;glyph:modelData.glyph;typeSize:12
                selected:tabs.selected===modelData.key
                onClicked:panel.selectFlightSection(modelData.key)
            }
        }
    }
}
