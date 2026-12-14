import QtQuick
import QtQuick.Controls.Basic
import "."
import "media.js" as M

MediaButton {
    id:box
    objectName:"mediaSource"
    required property var session
    property bool demo:false
    property var choices:session.sources || []
    readonly property string name:choices.find(s=>s.id===(session.source||session.selected))?.label || "Источник"
    readonly property var badge:M.badges[name.toLowerCase()]
    hint:"Выбрать плеер"
    onClicked:if(!demo && choices.length) menu.open()
    visible:choices.length>0
    Rectangle {
        x:box.px*.7;anchors.verticalCenter:parent.verticalCenter
        width:box.px*1.46;height:width;radius:width/2;color:box.badge?.color||box.accent
        Glyph { anchors.centerIn:parent;width:parent.width*.9;height:width;symbol:box.badge?.icon||"media";color:"#061719" }
    }
    MediaText { x:box.px*2.7;height:parent.height;width:parent.width-x-box.px*2;px:box.px;text:box.name }
    Glyph { x:parent.width-box.px*1.6;anchors.verticalCenter:parent.verticalCenter;width:box.px;height:width;symbol:"caret-down";color:"white" }
    Popup {
        id:menu;y:box.height+4;width:Math.max(box.width,box.px*16);x:box.width-width
        padding:6;height:Math.min(5,box.choices.length)*box.px*2.4+12
        background:Rectangle { color:Theme.surface;border.color:box.accent;radius:12 }
        contentItem:ListView {
            clip:true;model:box.choices
            delegate:MediaButton {
                required property var modelData
                objectName:"mediaChoice"+modelData.id
                chosen:modelData.id===(box.session.source||box.session.selected)
                width:ListView.view.width;height:box.px*2.4;flatInk:true
                MediaText { x:8;width:parent.width-16;height:parent.height;px:box.px;color:parent.ink;text:modelData.label+(modelData.title?" · "+modelData.title:"") }
                onClicked:{menu.close();panel.media.send("select",{source:modelData.id})}
            }
        }
    }
}
