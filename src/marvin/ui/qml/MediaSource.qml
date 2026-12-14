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
    readonly property string name:choices.find(s=>s.id===(session.source||session.selected))?.label || qsTranslate("MediaSource", "Source")
    readonly property var badge:M.badges[name.toLowerCase()]
    readonly property bool automatic:session.automatic!==false
    hint:(automatic?qsTranslate("MediaSource", "Automatic · "):qsTranslate("MediaSource", "Pinned · "))+name
    onClicked:if(!demo && choices.length) menu.open()
    visible:choices.length>0
    Rectangle {
        x:box.px*.7;anchors.verticalCenter:parent.verticalCenter
        width:box.px*1.46;height:width;radius:width/2;color:box.badge?.color||box.accent
        Glyph { anchors.centerIn:parent;width:parent.width*.9;height:width;symbol:box.badge?.icon||"media";color:"#061719" }
    }
    MediaText { x:box.px*2.7;height:parent.height;width:parent.width-x-box.px*2;px:box.px;text:box.name }
    Glyph { x:parent.width-box.px*1.6;anchors.verticalCenter:parent.verticalCenter;width:box.px;height:width;symbol:"caret-down";color:"white" }
    MediaMenu {
        id:menu;objectName:"mediaSources";prefix:"mediaChoice"
        trigger:box;accent:box.accent;textSize:box.px
        labels:[qsTranslate("MediaSource", "Automatic")].concat(box.choices.map(s=>qsTranslate("MediaSource", "Pin · ")+s.label+(s.title?" · "+s.title:"")))
        current:box.automatic?0:1+box.choices.findIndex(s=>s.id===(box.session.source||box.session.selected))
        onChosenAt:i=>{
            if(i===0)panel.media.send("select",{source:""})
            else if(box.choices[i-1])panel.media.send("select",{source:box.choices[i-1].id})
        }
    }
}
