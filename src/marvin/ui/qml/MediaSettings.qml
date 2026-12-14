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
    implicitHeight:small?2190:1160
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
        id:pick
        property var values:[]
        property var labels:values
        property string field
        property int selected:values.indexOf(s.prefs[field])
        x:347;width:228;height:46;px:22
        MediaText { x:14;width:parent.width-50;px:21;height:parent.height;text:pick.labels[pick.selected]??"Активный" }
        Glyph { x:188;y:12;width:23;height:23;symbol:"caret-down";color:s.ink }
        onClicked:menu.open()
        Popup {
            id:menu;width:315;y:parent.height;height:Math.min(6,pick.values.length)*56+10
            padding:5;background:Rectangle {color:Theme.surface;border.color:s.ink;radius:16}
            contentItem:ListView {
                clip:true;model:pick.labels
                delegate:MediaButton {
                    required property int index
                    required property var modelData
                    height:56;width:ListView.view.width;flatInk:true;chosen:index===pick.selected
                    MediaText { x:14;height:parent.height;width:parent.width-24;px:23;text:modelData;color:parent.ink }
                    onClicked:{ panel.preference(pick.field,pick.values[index]);menu.close() }
                }
            }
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
        x:60;y:s.small?256:218;spacing:10
        RowTitle {
            glyph:"key";label:"Горячая клавиша"
            MediaButton {
                x:365;width:210;height:46;text:s.capture?"Нажмите…":s.prefs.mediaHotkey;px:22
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
        MediaButton { x:-13;text:"Удалить историю";flatInk:true;ink:s.ink;symbol:"trash";onClicked:confirm.open() }
    }
    Item { x:s.small?-685:0;y:s.small?1010:0
    Item {
        x:700;y:270;width:790;height:260;clip:true
        Image { anchors.fill:parent;source:"media/space.jpg";fillMode:Image.PreserveAspectCrop }
        Rectangle { anchors.fill:parent;radius:18;border.color:s.ink;color:"#26071421" }
        Item {
            property real ratio:(s.expanded?.53:.91)*s.prefs[s.sizeKey]/100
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
    MediaButton { x:60;y:s.small?1025:1042;width:564;height:60;symbol:"media-games";text:"Игры для статистики";onClicked:profiles.open() }
    component Sheet:Popup {
        x:s.small?15:240;y:195;scale:s.small?.74:1;transformOrigin:Popup.TopLeft;width:1056;height:575;padding:45;modal:true;focus:true
        background:Rectangle { radius:35;color:Theme.surface;border.color:s.ink }
    }
    Sheet {
        id:confirm;height:360
        MediaText { px:40;strong:true;text:"Удалить историю музыки?" }
        MediaText { y:90;px:26;width:920;wrapMode:Text.Wrap;text:"Исчезнут прослушивания, сохранённые обложки, рейтинги и итоги всех лет. Настройки и список игр сохранятся. Отменить удаление нельзя." }
        MediaButton { y:205;text:"Отмена";onClicked:confirm.close() }
        MediaButton { x:620;y:205;ink:Theme.danger;text:"Удалить всю историю";onClicked:{confirm.close();panel.media.send("delete",{})} }
    }
    Sheet {
        id:profiles
        MediaText { px:38;strong:true;text:"Игры для статистики" }
        MediaText { y:68;px:24;text:"Встроенные профили     Elite Dangerous   ·   Forza Horizon 5" }
        ListView {
            x:0;y:121;width:965;height:186;clip:true
            model:Object.keys(s.games)
            delegate:Item {
                required property string modelData
                width:965;height:84
                MediaText { width:830;text:s.games[modelData];px:26;strong:true }
                MediaText { y:40;width:830;text:modelData;px:21;elide:Text.ElideMiddle }
                MediaButton { x:870;symbol:"trash";hint:"Убрать игру";onClicked:panel.media.send("remove_game",{executable:modelData,title:s.games[modelData]}) }
            }
        }
        MediaButton { y:335;text:"Выбрать .exe";symbol:"folder-open";onClicked:picker.open() }
        TextField {
            id:title;x:276;y:335;width:423;height:55;font.pixelSize:23;placeholderText:"Название игры";maximumLength:80;color:Theme.text;placeholderTextColor:Theme.muted
            background:Rectangle { color:Theme.bg;radius:14;border.color:s.ink }
        }
        MediaButton {
            x:735;y:335;text:"Добавить";enabled:!!s.file && !!title.text.trim();opacity:enabled?1:.4
            onClicked:{panel.media.send("add_game",{executable:s.file,title:title.text});s.file="";title.clear()}
        }
        MediaText { y:413;width:640;px:21;text:s.file;elide:Text.ElideMiddle }
        MediaButton { x:746;y:424;text:"Готово";onClicked:profiles.close() }
    }
    Dialogs.FileDialog {
        id:picker;title:"Исполняемый файл игры";nameFilters:["Игра (*.exe)"]
        onAccepted:{s.file=panel.media.localPath(selectedFile);title.text=s.file.split("/").pop().slice(0,-4)}
    }
}
