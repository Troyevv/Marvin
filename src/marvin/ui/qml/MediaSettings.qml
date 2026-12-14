import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Dialogs as Dialogs
import "media.js" as M
import "."

Item {
    id:s
    required property var controller
    readonly property var prefs:panel.preferences
    readonly property color ink:controller.ink
    property bool expanded:false
    property var games:({})
    property bool capture:false
    property string file:""
    readonly property var demo:M.demo()
    readonly property string anchorKey:expanded?"mediaPlayerAnchor":"mediaToastAnchor"
    readonly property string sizeKey:expanded?"mediaPlayerSize":"mediaToastSize"
    readonly property real margin:controller.gutter
    readonly property real start:controller.headerBottom+14
    readonly property real room:width-2*margin
    readonly property bool small:room<808
    readonly property bool stacked:room<340
    readonly property real listWidth:small?room:Math.min(510,Math.round(room*.43))
    readonly property real previewX:small?margin:2*margin+listWidth
    readonly property real previewY:small?gameButton.y+gameButton.height+32:start
    objectName:"mediaSettings"
    implicitHeight:Math.max(gameButton.y+gameButton.height,previewY+preview.implicitHeight)+28
    Component.onCompleted:if(!controller.testing)panel.media.send("games",{})
    Connections { target:panel.media;function onProfiles(value){s.games=value} }
    MediaScene { anchors.fill:parent;quiet:true }
    Rectangle { visible:!s.small;x:s.previewX-s.margin/2;y:s.start;width:1;height:parent.height-y-26;color:"#51779092" }
    MediaText { x:s.margin;y:s.start;px:28;strong:true;text:qsTranslate("MediaSettings", "Settings") }
    component RowTitle:Item {
        property string label:""
        property string glyph:""
        width:s.listWidth;height:s.stacked?72:38
        Glyph { y:8;width:21;height:21;symbol:parent.glyph;color:Theme.text }
        MediaText { x:32;height:36;text:parent.label;px:15 }
    }
    component Select:MediaButton {
        id:pick;objectName:field+"Button"
        property var values:[]
        property var labels:values
        property string field
        property int selected:values.indexOf(s.prefs[field])
        anchors.right:parent.right;y:s.stacked?36:2
        width:s.stacked?parent.width:Math.min(220,parent.width-190);height:34;px:14
        MediaText { x:12;width:parent.width-41;px:14;height:parent.height;text:pick.labels[pick.selected]??qsTranslate("MediaSettings", "Active") }
        Glyph { x:parent.width-25;y:10;width:14;height:14;symbol:"caret-down";color:s.ink }
        onClicked:menu.open()
        MediaMenu {
            id:menu;trigger:pick;accent:s.ink;textSize:14
            objectName:pick.field+"Menu";prefix:pick.field+"Option"
            labels:pick.labels;current:pick.selected
            onChosenAt:i=>panel.preference(pick.field,pick.values[i])
        }
    }
    component Toggle:MediaButton {
        property bool checkedState:false
        anchors.right:parent.right;y:5;width:44;height:27;flatInk:true
        background:Rectangle {
            radius:22;color:parent.checkedState?s.ink:"#48545a";border.width:parent.visualFocus?3:1;border.color:"white"
            Rectangle {
                x:parent.parent.checkedState?19:3;y:3;width:21;height:21;radius:18;color:"#fafafa"
                Behavior on x { NumberAnimation { duration:s.prefs.mediaMotion&&s.prefs.animations?140:0 } }
            }
        }
    }
    Column {
        id:settingsList;x:s.margin;y:s.start+54;spacing:4
        RowTitle {
            glyph:"key";label:qsTranslate("MediaSettings", "Shortcut")
            MediaButton {
                anchors.right:parent.right;y:s.stacked?36:2;width:150;height:34;hint:s.prefs.mediaHotkey
                MediaText {
                    anchors.centerIn:parent;width:parent.width-18;horizontalAlignment:Text.AlignHCenter
                    text:s.capture?qsTranslate("MediaSettings", "Press…"):s.prefs.mediaHotkey;px:14;fontSizeMode:Text.HorizontalFit;minimumPixelSize:12
                }
                onClicked:{s.capture=true;forceActiveFocus()}
                onActiveFocusChanged:if(!activeFocus)s.capture=false
                Keys.priority:Keys.BeforeItem
                Keys.onPressed:e=>{
                    if(!s.capture)return
                    e.accepted=true
                    if(e.key===Qt.Key_Escape){s.capture=false;return}
                    if([Qt.Key_Control,Qt.Key_Alt,Qt.Key_Shift].includes(e.key))return
                    panel.media.capture(e.key,e.modifiers)
                    s.capture=false
                }
            }
        }
        RowTitle { glyph:"monitor";label:qsTranslate("MediaSettings", "Monitor");Select { field:"mediaScreen";values:[""].concat(panel.screens);labels:[qsTranslate("MediaSettings", "Active")].concat(panel.screens) } }
        RowTitle { glyph:"corners-out";label:qsTranslate("MediaSettings", "Position");Select {field:s.anchorKey;values:[0,1,2,3,4,5,6,7,8];labels:[qsTranslate("MediaSettings", "Top left"),qsTranslate("MediaSettings", "Top"),qsTranslate("MediaSettings", "Top right"),qsTranslate("MediaSettings", "Left"),qsTranslate("MediaSettings", "Centre"),qsTranslate("MediaSettings", "Right"),qsTranslate("MediaSettings", "Bottom left"),qsTranslate("MediaSettings", "Bottom"),qsTranslate("MediaSettings", "Bottom right")]} }
        RowTitle { glyph:"desktop";label:qsTranslate("MediaSettings", "Size");Select { field:s.sizeKey;values:[75,85,100,115,125,150];labels:values.map(x=>x+"%") } }
        RowTitle {
            glyph:"circle";label:qsTranslate("MediaSettings", "Opacity")
            MediaScale { x:s.stacked?0:181;y:s.stacked?36:0;width:parent.width-x-50;height:36;line:6;accent:s.ink;value:(s.prefs.mediaOpacity-85)/15;onSetValue:f=>panel.preference("mediaOpacity",85+Math.round(15*f)) }
            MediaText { anchors.right:parent.right;y:s.stacked?44:8;text:s.prefs.mediaOpacity+"%";px:14 }
        }
        RowTitle { glyph:"timer";label:qsTranslate("MediaSettings", "Display time");Select { field:"mediaSeconds";values:[0,3,5,8,10];labels:values.map(v=>v?v+qsTranslate("MediaSettings", " s"):qsTranslate("MediaSettings", "Off")) } }
        RowTitle { height:38;glyph:"pulse";label:qsTranslate("MediaSettings", "Animations");Toggle { hint:parent.label;checkedState:s.prefs.mediaMotion;onClicked:panel.preference("mediaMotion",!checkedState) } }
        RowTitle { height:38;glyph:"media-games";label:qsTranslate("MediaSettings", "Show in games");Toggle { hint:parent.label;checkedState:s.prefs.mediaGames;onClicked:panel.preference("mediaGames",!checkedState) } }
        Rectangle { width:s.listWidth;height:1;color:"#507997af" }
        MediaText { height:52;px:24;strong:true;text:qsTranslate("MediaSettings", "History") }
        RowTitle {
            height:38;glyph:"clock-counter-clockwise";label:qsTranslate("MediaSettings", "Save history")
            Toggle { hint:parent.label;checkedState:!!s.controller.session.collecting;onClicked:panel.media.send("collect",{value:checkedState?0:1}) }
        }
        MediaButton { objectName:"clearMusic";x:-10;px:14;height:36;text:qsTranslate("MediaSettings", "Delete history");flatInk:true;ink:s.ink;symbol:"trash";onClicked:confirm.open() }
    }
    Column {
        id:preview;objectName:"mediaPreview";x:s.previewX;y:s.previewY
        width:s.width-x-s.margin;spacing:14
        MediaText { px:28;strong:true;text:qsTranslate("MediaSettings", "Preview") }
        Flow {
            width:parent.width;spacing:6
            MediaButton { text:qsTranslate("MediaSettings", "Track change");chosen:!s.expanded;px:14;height:36;onClicked:s.expanded=false }
            MediaButton { text:qsTranslate("MediaSettings", "Player");chosen:s.expanded;px:14;height:36;onClicked:s.expanded=true }
        }
    Item {
        width:parent.width;height:Math.max(150,Math.min(248,width*.35));clip:true
        Image { anchors.fill:parent;source:"media/space.jpg";fillMode:Image.PreserveAspectCrop }
        Rectangle { anchors.fill:parent;radius:18;border.color:s.ink;color:"#26071421" }
        Item {
            property real ratio:Math.min((s.expanded?.53:.91)*s.prefs[s.sizeKey]/100, (parent.height-28)/(s.expanded?346:90), (parent.width-28)/(s.expanded?820:368))
            width:(s.expanded?820:368)*ratio;height:(s.expanded?346:90)*ratio
            x:14+Math.max(0,parent.width-width-28)*(s.prefs[s.anchorKey]%3)/2
            y:14+Math.max(0,parent.height-height-28)*Math.floor(s.prefs[s.anchorKey]/3)/2
            MediaPlayer {
                width:s.expanded?820:368;height:s.expanded?346:90;transformOrigin:Item.TopLeft;scale:parent.ratio
                session:s.demo;demo:true;expanded:s.expanded;compact:!s.expanded
            }
        }
    }
    MediaText {
        visible:!!s.prefs.mediaScreen&&!panel.screens.includes(s.prefs.mediaScreen)
        width:parent.width;px:14;wrapMode:Text.Wrap;color:s.ink
        text:qsTranslate("MediaSettings", "Monitor disconnected. Using the active window’s display.")
    }
    Rectangle { width:parent.width;height:1;color:"#557997af" }
    MediaText { width:parent.width;wrapMode:Text.Wrap;px:23;strong:true;text:qsTranslate("MediaSettings", "Colour palette") }
    Column {
        width:parent.width;spacing:3
        Repeater {
            model:[qsTranslate("MediaSettings", "Cover palette"),qsTranslate("MediaSettings", "Theme palette"),qsTranslate("MediaSettings", "Cover background + theme accents")]
            MediaButton {
                required property int index
                required property string modelData
                width:parent.width;height:Math.max(36,paletteLabel.implicitHeight+8);flatInk:true;hint:modelData
                Rectangle {
                    x:6;anchors.verticalCenter:parent.verticalCenter;width:21;height:21;radius:11;color:"transparent";border.width:1.5;border.color:s.prefs.mediaPalette===index?s.ink:"white"
                    Rectangle { anchors.centerIn:parent;width:12;height:12;radius:6;color:s.ink;visible:s.prefs.mediaPalette===index }
                }
                MediaText { id:paletteLabel;x:40;width:parent.width-x;height:parent.height;wrapMode:Text.Wrap;px:16;text:modelData }
                onClicked:panel.preference("mediaPalette",index)
            }
        }
    }
    Rectangle { width:parent.width;height:1;color:"#557997af" }
    MediaButton { objectName:"mediaExample";anchors.horizontalCenter:parent.horizontalCenter;width:Math.min(234,parent.width);height:40;px:15;text:qsTranslate("MediaSettings", "Show example");symbol:"play";onClicked:panel.media.show(s.expanded,true) }
    }
    MediaButton {
        id:gameButton;objectName:"manageGames"
        x:s.margin;y:settingsList.y+settingsList.implicitHeight+12;width:s.listWidth;height:40;px:15
        symbol:"media-games";text:qsTranslate("MediaSettings", "Games to track");onClicked:profiles.open()
    }
    component Sheet:MediaPopup {
        id:sheet
        trigger:s;accent:s.ink;centered:true
        preferredWidth:680
        preferredHeight:body.implicitHeight+2*padding
        default property alias elements:body.data
        onOpened:page.contentY=0
        contentItem:Flickable {
            id:page
            objectName:sheet.objectName+"Scroll"
            clip:true;contentWidth:width;contentHeight:body.implicitHeight
            boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:ScrollBar {}
            Column { id:body;width:page.width-12;spacing:16 }
        }
    }
    component Action:MediaButton { px:16;height:40 }
    Sheet {
        id:confirm;objectName:"clearMusicDialog";preferredWidth:520
        MediaText { px:23;strong:true;width:parent.width;wrapMode:Text.Wrap;text:qsTranslate("MediaSettings", "Delete music history?") }
        MediaText {
            width:parent.width;px:16;wrapMode:Text.Wrap
            objectName:"mediaDeletionNotice"
            text:qsTranslate("MediaSettings", "All listening history in this profile, including stats, rankings and yearly reviews, will be deleted. Existing backups will stay unchanged.")
        }
        Flow {
            width:parent.width;spacing:12
            Action { text:qsTranslate("MediaSettings", "Cancel");onClicked:confirm.close() }
            Action { text:qsTranslate("MediaSettings", "Delete all history");ink:Theme.danger;onClicked:{confirm.close();panel.media.send("delete",{})} }
        }
    }
    Sheet {
        id:profiles;objectName:"gamesDialog"
        MediaText { px:24;strong:true;width:parent.width;wrapMode:Text.Wrap;text:qsTranslate("MediaSettings", "Games to track") }
        MediaText { px:16;width:parent.width;wrapMode:Text.Wrap;text:qsTranslate("MediaSettings", "Built-in profiles     Elite Dangerous   ·   Forza Horizon 5") }
        Rectangle { width:parent.width;height:1;color:"#447997af" }
        Flow {
            id:form;width:parent.width;spacing:10
            Action { id:browse;objectName:"browseGame";text:qsTranslate("MediaSettings", "Choose .exe");symbol:"folder-open";iconSize:18;onClicked:picker.open() }
            TextField {
                id:title;objectName:"gameTitle"
                width:form.width>=browse.width+add.width+195 ? form.width-browse.width-add.width-2*form.spacing : form.width
                height:40;padding:10;font.family:Theme.family;font.pixelSize:16;placeholderText:qsTranslate("MediaSettings", "Game name");maximumLength:80;color:Theme.text;placeholderTextColor:Theme.muted
                background:Rectangle { color:Theme.bg;radius:12;border.color:s.ink }
            }
            Action {
                id:add;objectName:"addGame";text:qsTranslate("MediaSettings", "Add");enabled:!!s.file && !!title.text.trim();opacity:enabled?1:.4
                onClicked:{panel.media.send("add_game",{executable:s.file,title:title.text});s.file="";title.clear()}
            }
        }
        MediaText { visible:!!s.file;width:parent.width;px:14;text:s.file;wrapMode:Text.Wrap }
        Repeater {
            model:profiles.visible?Object.keys(s.games):[]
            Item {
                required property string modelData
                width:parent.width;height:Math.max(44,description.implicitHeight)
                Column {
                    id:description;width:parent.width-remove.width-10;spacing:3
                    MediaText { width:parent.width;text:s.games[modelData]||"";px:16;strong:true;wrapMode:Text.Wrap }
                    MediaText { width:parent.width;text:modelData;px:14;color:Theme.muted;wrapMode:Text.Wrap }
                }
                Action { id:remove;anchors.right:parent.right;symbol:"trash";iconSize:18;hint:qsTranslate("MediaSettings", "Remove game");onClicked:panel.media.send("remove_game",{executable:modelData,title:s.games[modelData]}) }
            }
        }
        Action { objectName:"gamesDone";x:parent.width-width;text:qsTranslate("MediaSettings", "Done");onClicked:profiles.close() }
    }
    Dialogs.FileDialog {
        id:picker;title:qsTranslate("MediaSettings", "Game executable");nameFilters:[qsTranslate("MediaSettings", "Game (*.exe)")]
        onAccepted:{s.file=panel.media.localPath(selectedFile);title.text=s.file.split("/").pop().slice(0,-4)}
    }
}
