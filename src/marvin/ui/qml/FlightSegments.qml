import QtQuick

Item {
    id: track
    property var route: ({})
    readonly property bool known: typeof route.jump_index==="number" && route.total_jumps>0
    readonly property int count:known ? Math.min(route.total_jumps,Math.max(1,Math.floor(width/8))) : 0
    implicitHeight:6
    visible:known
    Row {
        anchors.fill:parent; spacing:3
        Repeater {
            // Compress long plans without rounding up confirmed progress.
            model:track.count
            Rectangle {
                required property int index
                readonly property real progress:track.route.jump_index/track.route.total_jumps
                readonly property real count:track.count
                width:Math.max(0,(track.width+3)/count-3);height:track.height
                color:(index+1)/count<=progress ? FlightTheme.good : index===Math.floor(progress*count)?FlightTheme.bright:FlightTheme.edge
                transform:Shear { xFactor:-.42 }
                Behavior on color { ColorAnimation { duration:Theme.motion(track,true) } }
            }
        }
    }
}
