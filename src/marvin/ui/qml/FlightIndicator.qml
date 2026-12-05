import QtQuick
import QtQuick.Layouts

Item {
    id:indicator
    implicitWidth:Math.max(228,line.implicitWidth+28)
    implicitHeight:40
    FlightFrame { anchors.fill:parent;cut:7 }
    RowLayout {
        id:line;x:14;width:parent.width-28;anchors.verticalCenter:parent.verticalCenter;spacing:9
        Glyph { symbol:"edgpt-emblem";color:FlightTheme.ink;Layout.preferredWidth:19;Layout.preferredHeight:19 }
        Txt { text:Theme.profile.toUpperCase();size:13;strong:true;font.letterSpacing:1.1;color:FlightTheme.bright }
        Rectangle { width:1;height:16;color:FlightTheme.edge }
        Txt {
            objectName:"flightHotkeyHint"
            text:panel.flightHotkeyActive || "Сочетание недоступно"
            size:13;strong:true;color:panel.flightHotkeyActive?FlightTheme.paper:FlightTheme.caution
            Layout.fillWidth:true;Layout.minimumWidth:0
            wrapMode:Text.NoWrap;fontSizeMode:Text.HorizontalFit;minimumPixelSize:11
        }
    }
    Accessible.role:Accessible.StaticText
    Accessible.name:Theme.profile.toUpperCase()+" Command · "+(panel.flightHotkeyActive || "Сочетание недоступно")
}
