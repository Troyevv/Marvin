import QtQuick
import "media.js" as M
import "."

Item {
    id:lib
    required property var controller
    readonly property var p:controller
    readonly property var d:p.library
    readonly property color ink:p.ink
    readonly property bool summary:p.mode==="summary"
    readonly property bool empty:!d.count
    readonly property var kinds:["artists","albums","tracks","history","games"]
    readonly property var names:["Исполнители","Альбомы","Треки","История","Во время игр"]
    readonly property var week:["Пн","Вт","Ср","Чт","Пт","Сб","Вс"]
    readonly property bool small:p.narrow
    readonly property int rowCount:Math.min(25,d.rows?.length||0)
    readonly property int listHeight:(small?680:580)+rowCount*105
    implicitHeight:summary?(small?2230:1230):p.mode==="rhythm"?(small?1320:1100):Math.max(1024,listHeight,p.keepHeight)
    MediaScene { anchors.fill:parent;story:lib.summary }
    MediaHorizon { x:6;y:94;width:parent.width-12;height:626;opacity:.53;visible:lib.summary }
    MediaButton { visible:!lib.summary;x:60;y:lib.small?151:102;text:"Назад";symbol:"caret-left";onClicked:lib.p.back() }
    MediaText {
        x:lib.summary?86:280;y:lib.small?162:115;px:lib.summary?20:30;strong:!lib.summary;width:lib.small?510:1110
        text:lib.summary?"Моя музыка  ·  "+(lib.p.anchor||new Date().toLocaleDateString(Qt.locale("ru_RU"),"d MMMM yyyy")):lib.p.caption
    }
    component Selector: MediaButton {
        id:selector
        // The selected label switches to bold. Reserve that width in both states.
        TextMetrics {
            id:measure
            font.family:Theme.family;font.pixelSize:Math.round(selector.px)
            font.weight:Font.Bold;text:selector.text
        }
        width:Math.ceil(measure.advanceWidth)+32
    }
    Row {
        x:lib.small?42:84;y:lib.small?220:159;spacing:5
        Repeater {
            model:lib.p.titles
            Selector {
                required property int index
                required property string modelData
                text:modelData;chosen:index===lib.p.period;flatInk:!chosen;px:22;height:48
                onClicked:lib.p.periodAt(index)
            }
        }
    }
    MediaText { x:90;y:lib.small?276:222;px:21;text:lib.p.session.collecting===false?"Сбор истории выключен":lib.p.anchor&&!lib.p.story?"Период с "+lib.p.anchor:"";color:lib.ink }
    Loader {
        active:lib.summary;sourceComponent:summaryBody
        width:parent.width;height:parent.height;y:lib.small?60:0
    }
    Component {
        id:summaryBody
        Item {
            MediaText { x:86;y:259;text:"Время прослушивания";px:28;color:Theme.warm?"#e4be96":"#b9d9ed" }
            MediaText {
                x:80;y:295;px:114;strong:true;width:690;height:129
                text:lib.empty?"—":M.duration(lib.d.ms);fontSizeMode:Text.HorizontalFit;minimumPixelSize:62
            }
            Rectangle { x:295;y:443;height:70;width:1;color:"#7094b6c4" }
            Repeater {
                model:["Прослушано","Уникальные треки"]
                Item {
                    required property int index
                    required property string modelData
                    x:index?343:86;y:425
                    MediaText { text:lib.d.count?(index?lib.d.unique:lib.d.count):"—";px:52;strong:true }
                    MediaText { y:65;text:modelData;px:24;color:Theme.muted }
                }
            }
            Item {
                x:lib.small?89:772;y:lib.small?575:128;width:654;height:380
                Repeater {
                    model:Math.min(3,lib.d.tracks?.length||0)
                    Item {
                        required property int index
                        readonly property var record:lib.d.tracks[index]
                        width:398-52*index;height:width;x:175*index;y:index*32
                        z:-index;rotation:index*3+4
                        Rectangle { anchors.fill:parent;x:10;y:14;radius:14;color:"#aa000000" }
                        MediaCover { anchors.fill:parent;cover:parent.record?.cover||"";curve:12 }
                        Rectangle { anchors.fill:parent;radius:12;color:"transparent";border.color:"#9fe0ffff" }
                        TapHandler { onTapped:lib.p.detail("tracks",parent.record) }
                    }
                }
                Rectangle { visible:!lib.empty;x:25;y:3;width:337;height:94;radius:10;gradient:Gradient{GradientStop{position:0;color:"#ba020910"}GradientStop{position:1;color:"transparent"}} }
                MediaText { visible:!lib.empty;x:40;y:4;width:314;horizontalAlignment:Text.AlignRight;text:"Чаще всего";px:30;strong:true }
                MediaText { visible:!lib.empty;x:40;y:42;width:314;horizontalAlignment:Text.AlignRight;text:lib.d.artists?.[0]?.name||lib.d.tracks?.[0]?.name||"";px:25 }
                MediaText { visible:lib.empty;x:26;y:145;width:540;wrapMode:Text.Wrap;px:36;text:lib.p.loading?"Загружаем историю…":"За этот период нет прослушиваний" }
            }
            Item { y:lib.small?450:0
            MediaButton { x:66;y:543;flatInk:true;px:31;text:"Ритм недели";hint:"По дням и часам";onClicked:lib.p.go("rhythm","tracks","Ритм прослушивания") }
            MediaChart { x:86;y:614;width:648;height:181;values:lib.d.weekdays||[];labels:lib.week;TapHandler { onTapped:lib.p.go("rhythm","tracks","Ритм прослушивания") } }
            }
            Item { x:lib.small?-744:0;y:lib.small?746:0
            Rectangle { visible:!lib.small;x:790;y:550;width:1;height:240;color:"#406699bb" }
            MediaButton { x:824;y:543;flatInk:true;px:31;text:"Во время игр";onClicked:lib.p.go("list","games","Во время игр") }
            MediaText { x:842;y:652;visible:!lib.d.games?.length;px:24;color:Theme.muted;text:"Нет подтверждённых игровых интервалов" }
            Repeater {
                model:Math.min(2,lib.d.games?.length||0)
                MediaButton {
                    required property int index
                    readonly property var modelData:lib.d.games?.[index]||{}
                    x:840;y:609+index*104;width:588;height:95;flatInk:true
                    MediaCover { width:215;height:90;curve:12;cover:M.gameArt(modelData) }
                    MediaText { x:240;y:6;width:342;px:26;strong:true;text:modelData.name||"" }
                    MediaText { x:240;y:45;px:23;color:lib.ink;text:M.duration(modelData.ms) }
                    onClicked:lib.p.detail("games",modelData)
                }
            }
            }
            Item { y:lib.small?746:0
            Rectangle { x:78;y:838;width:lib.small?650:1380;height:1;color:"#406699bb" }
            Row {
                x:81;y:862;spacing:17
                Repeater {
                    model:Math.min(3,lib.d.history?.length||0)
                    MediaCover { required property int index;width:128;curve:8;cover:lib.d.history?.[index]?.cover||"" }
                }
                Column {
                    y:25;spacing:6
                    MediaText { width:234;text:lib.d.history?.[0]?.name||"";px:25;strong:true }
                    MediaText { width:234;text:lib.d.history?.[0]?.artist||"";px:22;color:Theme.muted }
                }
            }
            MediaButton { x:lib.small?80:818;y:lib.small?1025:880;width:290;height:84;text:"История   ›";symbol:"clock-counter-clockwise";px:26;onClicked:lib.p.go("list","history","История") }
            MediaButton { x:lib.small?415:1136;y:lib.small?1025:880;width:308;height:84;text:"Итоги года   ›";symbol:"media-bars";px:26;onClicked:lib.p.go("year","tracks","Итоги года") }
            Grid {
                columns:lib.small?2:4;x:80;y:lib.small?1140:1030;spacing:24
                Repeater {
                    model:lib.names.slice(0,3)
                    MediaButton {
                        required property int index
                        required property string modelData
                        text:modelData;width:296;height:72;px:25
                        onClicked:lib.p.go("list",lib.kinds[index],modelData)
                    }
                }
                MediaButton { width:lib.small?322:403;height:72;px:25;text:"Личные рекорды";symbol:"flag";onClicked:lib.p.go("rhythm","tracks","Личные рекорды") }
            }
            MediaText { x:92;y:lib.small?1350:1144;px:24;color:Theme.muted;text:lib.d.records?.length?"Самый музыкальный день   ·   "+lib.d.records[0].date+"     "+M.duration(lib.d.records[0].ms):"" }
        }
    }
    }
    Loader {
        active:!lib.summary;y:lib.small?60:0;width:parent.width;height:parent.height
        sourceComponent:lib.p.mode==="rhythm"?rhythm:details
    }
    Component {
        id:rhythm
        Item {
            MediaText { x:90;y:265;text:"По дням недели";px:32;strong:true }
            MediaChart { x:90;y:330;values:lib.d.weekdays||[];labels:lib.week;width:lib.small?645:1320;height:220 }
            MediaText { x:90;y:565;text:"По времени суток";px:32;strong:true }
            MediaChart { x:90;y:630;values:lib.d.hours||[];width:lib.small?645:1320;height:220 }
            Grid {
                columns:lib.small?1:2;x:90;y:915;spacing:22
                Repeater {
                    model:lib.d.records?.length||0
                    MediaButton {
                        required property int index
                        readonly property var modelData:lib.d.records?.[index]||{}
                        width:638;height:86;px:25
                        text:(modelData.period==="day"?"День":"Неделя")+"  ·  "+modelData.date+"  ·  "+M.duration(modelData.ms)
                        onClicked:{lib.p.go("list","history",text);lib.p.periodAt(modelData.period==="day"?0:1,modelData.date)}
                    }
                }
            }
        }
    }
    Component {
        id:details
        Item {
            MediaText { x:86;y:261;px:36;strong:true;text:M.duration(lib.d.ms)+"    ·    Прослушано "+(lib.d.count||0) }
            Flow {
                width:lib.small?754:1380;x:lib.small?40:86;y:334;spacing:12
                Repeater {
                    model:lib.kinds
                    Selector {
                        required property int index
                        required property string modelData
                        visible:!(modelData in lib.p.filters) && (!lib.p.filters.tracks || index>=3) && (!lib.p.filters.albums||index>=2)
                        chosen:lib.p.section===modelData;text:lib.names[index];px:24
                        onClicked:{lib.p.section=modelData;lib.p.offset=0;lib.p.request()}
                    }
                }
            }
            MediaText { visible:!lib.d.rows?.length;x:90;y:496;px:30;text:lib.p.loading?"Загрузка…":"За этот период нет записей" }
            Item {
                x:lib.small?15:80;y:lib.small?480:411
                width:lib.small?790:1375;height:lib.rowCount*105+60
                Repeater {
                    // Fixed slots keep focus, image state and geometry on refresh.
                    model:25
                    Loader {
                        id:slot
                        required property int index
                        y:index*105;width:parent.width;height:100
                        active:index<lib.rowCount
                        sourceComponent:MediaButton {
                        readonly property int index:slot.index
                        objectName:"mediaRow"+index
                        readonly property var modelData:lib.d.rows?.[index]||{}
                        width:lib.small?790:1375;height:100;flatInk:true
                        MediaText { x:6;height:100;text:lib.d.section==="history"?"":((lib.d.offset||0)+index+1);px:24;color:lib.ink }
                        MediaCover { x:89;y:6;width:88;cover:modelData.cover||"" }
                        MediaText { x:195;y:13;width:lib.small?305:650;px:29;strong:true;text:modelData.name||"" }
                        MediaText { x:195;y:54;width:lib.small?305:700;px:21;color:Theme.muted;text:(modelData.artist||"")+(modelData.start?"   "+new Date(modelData.start).toLocaleString(Qt.locale("ru_RU"),"d MMM yyyy, HH:mm"):"")+(modelData.repeated?"  ·  Повтор":"") }
                        MediaText { x:lib.small?515:920;height:100;px:lib.small?21:27;text:M.duration(modelData.ms) }
                        MediaText { x:lib.small?673:1175;height:100;px:22;text:"× "+modelData.count }
                        Glyph { visible:!(lib.p.filters.tracks&&lib.d.section==="history");x:lib.small?748:1300;y:36;width:29;height:29;symbol:"caret-right";color:lib.ink }
                        onClicked:if(!(lib.p.filters.tracks&&lib.d.section==="history"))lib.p.detail(lib.d.section,modelData)
                        }
                    }
                }
                Row {
                    y:lib.rowCount*105
                    spacing:32
                    MediaButton { visible:lib.p.offset>0;text:"Предыдущие";onClicked:{lib.p.offset-=25;lib.p.scrollTo();lib.p.request()} }
                    MediaButton { visible:lib.p.offset+25<lib.d.size;text:"Ещё 25";onClicked:{lib.p.offset+=25;lib.p.scrollTo();lib.p.request()} }
                }
            }
        }
    }
}
