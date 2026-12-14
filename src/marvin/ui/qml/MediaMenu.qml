import QtQuick
import QtQuick.Controls.Basic
import "."

MediaPopup {
    id: menu
    required property var labels
    required property int current
    required property real textSize
    property string prefix:""
    signal chosenAt(int row)
    readonly property int fontPx: Math.max(13,Math.min(18,Math.round(textSize*target.width/Math.max(1,trigger.width))))
    preferredWidth:Math.max(target.width,Math.min(440,Math.max(17*fontPx,metrics.advanceWidth+52)))
    preferredHeight:Math.min(6*rowHeight,entries.implicitHeight)+padding*2
    readonly property int rowHeight:Math.round(fontPx*2.6)
    TextMetrics {
        id:metrics
        font.family:Theme.family;font.pixelSize:menu.fontPx
        text:menu.visible?menu.labels.reduce((a,b)=>a.length>b.length?a:b,""):""
    }
    onOpened: {
        let item=rows.itemAt(current)
        list.contentY=item?Math.min(item.y,Math.max(0,list.contentHeight-list.height)):0
    }
    contentItem:Flickable {
        id:list
        clip:true
        contentWidth:width;contentHeight:entries.implicitHeight
        boundsBehavior:Flickable.StopAtBounds
        ScrollBar.vertical:ScrollBar {}
        Column {
            id:entries
            width:list.width-9
            Repeater {
                id:rows
                model:menu.visible?menu.labels.length:0
                delegate:MediaButton {
                    id:option
                    required property int index
                    readonly property string modelData:menu.labels[index]||""
                    objectName:menu.prefix+index
                    width:entries.width
                    height:Math.max(menu.rowHeight,label.implicitHeight+14)
                    chosen:index===menu.current
                    flatInk:true
                    Accessible.name:modelData
                    MediaText {
                        id:label
                        x:12;width:parent.width-24
                        anchors.verticalCenter:parent.verticalCenter
                        px:menu.fontPx;text:option.modelData;color:option.ink
                        wrapMode:Text.Wrap;elide:Text.ElideNone
                    }
                    onActiveFocusChanged:if(activeFocus){
                        if(y<list.contentY)list.contentY=y
                        else if(y+height>list.contentY+list.height)list.contentY=y+height-list.height
                    }
                    onClicked:{menu.chosenAt(index);menu.close()}
                }
            }
        }
    }
}
