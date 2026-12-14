import QtQuick
import "."

Item {
    id:chart
    property var values:[]
    property var labels:[]
    property color accent:Theme.warm?"#ffb14f":"#8fdcff"
    readonly property real peak:Math.max(1,...values)
    Rectangle { width:parent.width;y:parent.height-36;height:1;color:Qt.alpha(chart.accent,.65) }
    Row {
        anchors.fill:parent
        Repeater {
            model:chart.labels.length || chart.values.length
            Item {
                required property int index
                readonly property real modelData:chart.values[index]||0
                width:chart.width/Math.max(1,chart.labels.length,chart.values.length);height:chart.height
                Rectangle {
                    anchors.horizontalCenter:parent.horizontalCenter
                    width:parent.width*.59;height:(parent.height-38)*parent.modelData/chart.peak
                    y:parent.height-height-36;topLeftRadius:7;topRightRadius:7
                    gradient:Gradient {
                        GradientStop { position:0;color:Qt.lighter(chart.accent,1.17) }
                        GradientStop { position:1;color:Qt.alpha(chart.accent,.38) }
                    }
                    Behavior on height { enabled:panel.preferences.animations && panel.preferences.mediaMotion;NumberAnimation {duration:300;easing.type:Easing.OutCubic} }
                }
                MediaText { y:parent.height-32+(chart.width<430 && chart.values.length>15?parent.index%2*14:0);px:chart.values.length>15?11:14;anchors.horizontalCenter:parent.horizontalCenter;text:chart.labels[parent.index]??parent.index }
            }
        }
    }
}
