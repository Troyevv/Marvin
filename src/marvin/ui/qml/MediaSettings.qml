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
    readonly property bool small:controller.narrow
    objectName:"mediaSettings"
    implicitHeight:Math.max(gameButton.y+gameButton.height+36,(small?1010:0)+1008)
    Component.onCompleted:if(!controller.testing)panel.media.send("games",{})
    Connections { target:panel.media;function onProfiles(value){s.games=value} }
    MediaScene { anchors.fill:parent;quiet:true }
    Rectangle { visible:!s.small;x:666;y:112;width:1;height:890;color:"#51779092" }
    MediaText { x:56;y:s.small?162:117;px:47;strong:true;text:"Настройки" }
    Item { x:s.small?-685:0;y:s.small?1010:0
    MediaText { x:706;y:117;px:47;strong:true;text:"Предпросмотр" }
    Row {
        x:710;y:190;spacing:5
        MediaButton { text:"Смена трека";chosen:!s.expanded;width:215;onClicked:s.expanded=false }
        MediaButton { text:"Плеер";chosen:s.expanded;width:165;onClicked:s.expanded=true }
    }
    }
    component RowTitle:Item {
        property string label:""
        property string glyph:""
        width:573;height:56
        Glyph { y:12;width:34;height:32;symbol:parent.glyph;color:Theme.text }
        MediaText { x:64;height:parent.height;text:parent.label;px:25 }
    }
    component Select:MediaButton {
        id:pick;objectName:field+"Button"
        property var values:[]
        property var labels:values
        property string field
        property int selected:values.indexOf(s.prefs[field])
        x:347;width:228;height:46;px:22
        MediaText { x:14;width:parent.width-50;px:21;height:parent.height;text:pick.labels[pick.selected]??"Активный" }
        Glyph { x:188;y:12;width:23;height:23;symbol:"caret-down";color:s.ink }
        onClicked:menu.open()
        MediaMenu {
            id:menu;trigger:pick;accent:s.ink;textSize:21
            objectName:pick.field+"Menu";prefix:pick.field+"Option"
            labels:pick.labels;current:pick.selected
            onChosenAt:i=>panel.preference(pick.field,pick.values[i])
        }
    }
    component Toggle:MediaButton {
        property bool checkedState:false
        x:506;width:68;height:43;flatInk:true
        background:Rectangle {
            radius:22;color:parent.checkedState?s.ink:"#48545a";border.width:parent.visualFocus?3:1;border.color:"white"
            Rectangle {
                x:parent.parent.checkedState?30:4;y:4;width:35;height:35;radius:18;color:"#fafafa"
                Behavior on x { NumberAnimation { duration:s.prefs.mediaMotion&&s.prefs.animations?140:0 } }
            }
        }
    }
    Column {
        id:settingsList;x:60;y:s.small?256:218;spacing:s.small?10:5
        RowTitle {
            glyph:"key";label:"Горячая клавиша"
            MediaButton {
                x:365;width:210;height:46;hint:s.prefs.mediaHotkey
                MediaText {
                    anchors.centerIn:parent;width:parent.width-18;horizontalAlignment:Text.AlignHCenter
                    text:s.capture?"Нажмите…":s.prefs.mediaHotkey;px:22;fontSizeMode:Text.HorizontalFit;minimumPixelSize:16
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
        RowTitle { glyph:"monitor";label:"Монитор";Select { field:"mediaScreen";values:[""].concat(panel.screens);labels:["Активный"].concat(panel.screens) } }
        RowTitle { glyph:"corners-out";label:"Положение";Select {field:s.anchorKey;values:[0,1,2,3,4,5,6,7,8];labels:["Слева вверху","Вверху","Справа вверху","Слева","По центру","Справа","Слева внизу","Внизу","Справа внизу"]} }
        RowTitle { glyph:"desktop";label:"Размер";Select { field:s.sizeKey;values:[75,85,100,115,125,150];labels:values.map(x=>x+"%") } }
        RowTitle {
            glyph:"circle";label:"Непрозрачность"
            MediaScale { x:313;width:185;height:50;line:9;accent:s.ink;value:(s.prefs.mediaOpacity-85)/15;onSetValue:f=>panel.preference("mediaOpacity",85+Math.round(15*f)) }
            MediaText { x:520;y:10;text:s.prefs.mediaOpacity+"%";px:23 }
        }
        RowTitle { glyph:"timer";label:"Время показа";Select { field:"mediaSeconds";values:[0,3,5,8,10];labels:values.map(v=>v?v+" с":"Выкл.") } }
        RowTitle { glyph:"pulse";label:"Анимации";Toggle { hint:parent.label;checkedState:s.prefs.mediaMotion;onClicked:panel.preference("mediaMotion",!checkedState) } }
        RowTitle { glyph:"media-games";label:"Показывать в играх";Toggle { hint:parent.label;checkedState:s.prefs.mediaGames;onClicked:panel.preference("mediaGames",!checkedState) } }
        Rectangle { width:575;height:1;color:"#507997af" }
        MediaText { height:83;px:42;strong:true;text:"История" }
        RowTitle {
            glyph:"clock-counter-clockwise";label:"Сохранять историю"
            Toggle { hint:parent.label;checkedState:!!s.controller.session.collecting;onClicked:panel.media.send("collect",{value:checkedState?0:1}) }
        }
        MediaButton { objectName:"clearMusic";x:-13;text:"Удалить историю";flatInk:true;ink:s.ink;symbol:"trash";onClicked:confirm.open() }
    }
    Item { x:s.small?-685:0;y:s.small?1010:0
    Item {
        x:700;y:270;width:790;height:260;clip:true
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
    MediaText { x:710;y:548;px:21;text:s.prefs.mediaScreen&&!panel.screens.includes(s.prefs.mediaScreen)?"Монитор отключён. Используется экран активного окна.":"";color:s.ink }
    Rectangle { x:700;y:585;width:785;height:1;color:"#557997af" }
    MediaText { x:710;y:600;px:38;strong:true;text:"Цветовая палитра" }
    Column {
        x:704;y:663;spacing:3
        Repeater {
            model:["Палитра обложки","Палитра темы","Фон обложки + акценты темы"]
            MediaButton {
                required property int index
                required property string modelData
                width:730;height:55;flatInk:true;hint:modelData
                Rectangle {
                    x:9;y:10;width:33;height:33;radius:17;color:"transparent";border.width:2;border.color:s.prefs.mediaPalette===index?s.ink:"white"
                    Rectangle { anchors.centerIn:parent;width:19;height:19;radius:10;color:s.ink;visible:s.prefs.mediaPalette===index }
                }
                MediaText { x:64;height:parent.height;px:26;text:modelData }
                onClicked:panel.preference("mediaPalette",index)
            }
        }
    }
    Rectangle { x:700;y:866;width:785;height:1;color:"#557997af" }
    MediaButton { x:915;y:904;width:360;height:64;text:"Показать пример";symbol:"play";onClicked:panel.media.show(s.expanded,true) }
    }
    MediaButton {
        id:gameButton;objectName:"manageGames"
        x:60;y:settingsList.y+settingsList.implicitHeight+12;width:564;height:60
        symbol:"media-games";text:"Игры для статистики";onClicked:profiles.open()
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
        MediaText { px:23;strong:true;width:parent.width;wrapMode:Text.Wrap;text:"Удалить историю музыки?" }
        MediaText {
            width:parent.width;px:16;wrapMode:Text.Wrap
            text:"Исчезнут прослушивания, сохранённые обложки, рейтинги и итоги всех лет. Настройки и список игр сохранятся. Отменить удаление нельзя."
        }
        Flow {
            width:parent.width;spacing:12
            Action { text:"Отмена";onClicked:confirm.close() }
            Action { text:"Удалить всю историю";ink:Theme.danger;onClicked:{confirm.close();panel.media.send("delete",{})} }
        }
    }
    Sheet {
        id:profiles;objectName:"gamesDialog"
        MediaText { px:24;strong:true;width:parent.width;wrapMode:Text.Wrap;text:"Игры для статистики" }
        MediaText { px:16;width:parent.width;wrapMode:Text.Wrap;text:"Встроенные профили     Elite Dangerous   ·   Forza Horizon 5" }
        Rectangle { width:parent.width;height:1;color:"#447997af" }
        Flow {
            id:form;width:parent.width;spacing:10
            Action { id:browse;objectName:"browseGame";text:"Выбрать .exe";symbol:"folder-open";iconSize:18;onClicked:picker.open() }
            TextField {
                id:title;objectName:"gameTitle"
                width:form.width>=browse.width+add.width+195 ? form.width-browse.width-add.width-2*form.spacing : form.width
                height:40;padding:10;font.family:Theme.family;font.pixelSize:16;placeholderText:"Название игры";maximumLength:80;color:Theme.text;placeholderTextColor:Theme.muted
                background:Rectangle { color:Theme.bg;radius:12;border.color:s.ink }
            }
            Action {
                id:add;objectName:"addGame";text:"Добавить";enabled:!!s.file && !!title.text.trim();opacity:enabled?1:.4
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
                Action { id:remove;anchors.right:parent.right;symbol:"trash";iconSize:18;hint:"Убрать игру";onClicked:panel.media.send("remove_game",{executable:modelData,title:s.games[modelData]}) }
            }
        }
        Action { objectName:"gamesDone";x:parent.width-width;text:"Готово";onClicked:profiles.close() }
    }
    Dialogs.FileDialog {
        id:picker;title:"Исполняемый файл игры";nameFilters:["Игра (*.exe)"]
        onAccepted:{s.file=panel.media.localPath(selectedFile);title.text=s.file.split("/").pop().slice(0,-4)}
    }
}
