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
    MediaText { x:s.margin;y:s.start;px:28;strong:true;text:"Настройки" }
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
        MediaText { x:12;width:parent.width-41;px:14;height:parent.height;text:pick.labels[pick.selected]??"Активный" }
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
            glyph:"key";label:"Горячие клавиши"
            MediaButton {
                objectName:"manageMediaKeys";anchors.right:parent.right;y:s.stacked?36:2
                width:150;height:34;px:14;text:"Настроить";onClicked:shortcuts.open()
            }
        }
        RowTitle { glyph:"monitor";label:"Монитор";Select { field:"mediaScreen";values:[""].concat(panel.screens);labels:["Активный"].concat(panel.screens) } }
        RowTitle { glyph:"corners-out";label:"Положение";Select {field:s.anchorKey;values:[0,1,2,3,4,5,6,7,8];labels:["Слева вверху","Вверху","Справа вверху","Слева","По центру","Справа","Слева внизу","Внизу","Справа внизу"]} }
        RowTitle { glyph:"desktop";label:"Размер";Select { field:s.sizeKey;values:[75,85,100,115,125,150];labels:values.map(x=>x+"%") } }
        RowTitle {
            glyph:"circle";label:"Непрозрачность"
            MediaScale { x:s.stacked?0:181;y:s.stacked?36:0;width:parent.width-x-50;height:36;line:6;accent:s.ink;value:(s.prefs.mediaOpacity-85)/15;onSetValue:f=>panel.preference("mediaOpacity",85+Math.round(15*f)) }
            MediaText { anchors.right:parent.right;y:s.stacked?44:8;text:s.prefs.mediaOpacity+"%";px:14 }
        }
        RowTitle { glyph:"timer";label:"Время показа";Select { field:"mediaSeconds";values:[0,3,5,8,10];labels:values.map(v=>v?v+" с":"Выкл.") } }
        RowTitle { height:38;glyph:"pulse";label:"Анимации";Toggle { hint:parent.label;checkedState:s.prefs.mediaMotion;onClicked:panel.preference("mediaMotion",!checkedState) } }
        component VolumeOption:Item {
            required property string label
            required property string field
            width:s.listWidth;height:Math.max(38,caption.implicitHeight+10)
            Glyph { y:8;width:21;height:21;symbol:"media-volume";color:Theme.text }
            MediaText {
                id:caption;x:32;width:parent.width-90;anchors.verticalCenter:parent.verticalCenter
                text:parent.label;px:15;wrapMode:Text.WordWrap
            }
            Toggle {
                objectName:parent.field+"Toggle";anchors.verticalCenter:parent.verticalCenter
                hint:parent.field==="mediaSystemVolumeOSD" ? "Marvin управляет клавишами громкости и отключения звука. Выключите, чтобы вернуть их Windows." : parent.label
                checkedState:s.prefs[parent.field]
                onClicked:panel.preference(parent.field,!checkedState)
            }
        }
        VolumeOption { field:"mediaPlayerVolumeOSD";label:"Показывать индикатор громкости плеера" }
        VolumeOption { field:"mediaSystemVolumeOSD";label:"Показывать индикатор системной громкости Marvin" }
        MediaText {
            objectName:"volumeKeyStatus";x:32;width:s.listWidth-32;px:13
            color:Theme.warm?"#ffce98":"#a8defa"
            wrapMode:Text.WordWrap
            text:s.prefs.mediaSystemVolumeOSD && panel.media.outputStatus ? panel.media.outputStatus
                 : "При включении Marvin обрабатывает клавиши громкости и отключения звука."
        }
        RowTitle { height:38;glyph:"media-games";label:"Показывать в играх";Toggle { hint:parent.label;checkedState:s.prefs.mediaGames;onClicked:panel.preference("mediaGames",!checkedState) } }
        Rectangle { width:s.listWidth;height:1;color:"#507997af" }
        MediaText { height:52;px:24;strong:true;text:"История" }
        RowTitle {
            height:38;glyph:"clock-counter-clockwise";label:"Сохранять историю"
            Toggle { hint:parent.label;checkedState:!!s.controller.session.collecting;onClicked:panel.media.send("collect",{value:checkedState?0:1}) }
        }
        MediaButton { objectName:"clearMusic";x:-10;px:14;height:36;text:"Удалить историю";flatInk:true;ink:s.ink;symbol:"trash";onClicked:confirm.open() }
    }
    Column {
        id:preview;objectName:"mediaPreview";x:s.previewX;y:s.previewY
        width:s.width-x-s.margin;spacing:14
        MediaText { px:28;strong:true;text:"Предпросмотр" }
        Flow {
            width:parent.width;spacing:6
            MediaButton { text:"Смена трека";chosen:!s.expanded;px:14;height:36;onClicked:s.expanded=false }
            MediaButton { text:"Плеер";chosen:s.expanded;px:14;height:36;onClicked:s.expanded=true }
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
            Loader {
                width:s.expanded?820:368;height:s.expanded?346:90;transformOrigin:Item.TopLeft;scale:parent.ratio
                sourceComponent:s.expanded ? playerPreview : toastPreview
            }
            Component { id:playerPreview; MediaPlayer { session:s.demo;demo:true;expanded:true } }
            Component { id:toastPreview; MediaToast { session:s.demo } }
        }
    }
    MediaText {
        visible:!!s.prefs.mediaScreen&&!panel.screens.includes(s.prefs.mediaScreen)
        width:parent.width;px:14;wrapMode:Text.Wrap;color:s.ink
        text:"Монитор отключён. Используется экран активного окна."
    }
    Rectangle { width:parent.width;height:1;color:"#557997af" }
    MediaText { width:parent.width;wrapMode:Text.Wrap;px:23;strong:true;text:"Цветовая палитра" }
    Column {
        width:parent.width;spacing:3
        Repeater {
            model:["Палитра обложки","Палитра темы","Фон обложки + акценты темы"]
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
    MediaButton { objectName:"mediaExample";anchors.horizontalCenter:parent.horizontalCenter;width:Math.min(234,parent.width);height:40;px:15;text:"Показать пример";symbol:"play";onClicked:panel.media.show(s.expanded,true) }
    }
    MediaButton {
        id:gameButton;objectName:"manageGames"
        x:s.margin;y:settingsList.y+settingsList.implicitHeight+12;width:s.listWidth;height:40;px:15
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
        id:shortcuts;objectName:"mediaKeys";preferredWidth:620
        onClosed:panel.media.record("")
        MediaText { px:24;strong:true;width:parent.width;text:"Горячие клавиши" }
        MediaText {
            width:parent.width;px:15;color:Theme.muted;wrapMode:Text.Wrap
            text:"Выберите назначение и нажмите сочетание с Ctrl или Alt. Esc отменяет ввод. Клавиши работают и при скрытом окне Marvin."
        }
        Repeater {
            model:[
                ["mediaHotkey","Открыть или скрыть плеер"],
                ["mediaNext","Следующий трек"],
                ["mediaPrevious","Предыдущий трек"],
                ["mediaToggle","Воспроизведение / пауза"],
                ["mediaLouder","Громче"],
                ["mediaQuieter","Тише"],
                ["mediaMute","Включить / выключить звук"]
            ]
            delegate:Column {
                id:entry
                required property var modelData
                readonly property string field:modelData[0]
                readonly property string chord:s.prefs[field]||""
                readonly property bool recording:panel.media.recording===field
                width:parent.width;spacing:5
                Flow {
                    width:parent.width;spacing:8
                    MediaText {
                        height:36;width:parent.width<510?parent.width:parent.width-controls.width-8
                        px:15;text:entry.modelData[1];fontSizeMode:Text.HorizontalFit;minimumPixelSize:12
                    }
                    Row {
                        id:controls;spacing:6
                        MediaButton {
                            objectName:entry.field+"Bind";width:170;height:36;chosen:entry.recording
                            Accessible.name:entry.modelData[1]+", "+caption.text
                            MediaText {
                                id:caption;anchors.centerIn:parent;width:parent.width-12;color:parent.ink
                                horizontalAlignment:Text.AlignHCenter;px:15;fontSizeMode:Text.HorizontalFit;minimumPixelSize:11
                                text:entry.recording?"Нажмите…":entry.chord||"Не назначено"
                            }
                            onClicked:{forceActiveFocus();panel.media.record(entry.recording?"":entry.field)}
                            onActiveFocusChanged:if(!activeFocus&&entry.recording)panel.media.record("")
                            Keys.priority:Keys.BeforeItem
                            Keys.onPressed:e=>{
                                if(!entry.recording)return
                                e.accepted=true
                                if(e.key===Qt.Key_Escape){panel.media.record("");return}
                                if(e.isAutoRepeat||[Qt.Key_Control,Qt.Key_Alt,Qt.Key_Shift,Qt.Key_Meta].includes(e.key))return
                                panel.media.capture(e.key,e.modifiers)
                            }
                        }
                        MediaButton {
                            objectName:entry.field+"Clear";width:98;height:36;px:14;text:"Отключить"
                            enabled:!!entry.chord;opacity:enabled?1:.45
                            Accessible.name:"Отключить назначение · "+entry.modelData[1]
                            onClicked:panel.media.assign(entry.field,"")
                        }
                    }
                }
                MediaText {
                    visible:!!text;width:parent.width;px:14;wrapMode:Text.Wrap;color:Theme.danger
                    text:panel.media.shortcutErrors[entry.field]||""
                }
            }
        }
        Action { text:"Готово";onClicked:shortcuts.close() }
    }
    Sheet {
        id:confirm;objectName:"clearMusicDialog";preferredWidth:520
        MediaText { px:23;strong:true;width:parent.width;wrapMode:Text.Wrap;text:"Удалить историю музыки?" }
        MediaText {
            width:parent.width;px:16;wrapMode:Text.Wrap
            objectName:"mediaDeletionNotice"
            text:"Вся история прослушиваний текущего профиля, включая статистику, рейтинги и итоги года, будет удалена. Ранее созданные резервные копии не будут изменены."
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
