import QtQuick
import "media.js" as M
import "."

Item {
    id:lib
    objectName:"mediaLibrary"
    required property var controller
    readonly property var p:controller
    readonly property var d:p.library
    readonly property color ink:p.ink
    readonly property bool summary:p.mode==="summary"
    readonly property bool empty:!d.count
    readonly property var kinds:["artists","albums","tracks","history","games"]
    readonly property var names:[qsTranslate("MediaLibrary", "Artists"),qsTranslate("MediaLibrary", "Albums"),qsTranslate("MediaLibrary", "Tracks"),qsTranslate("MediaLibrary", "History"),qsTranslate("MediaLibrary", "While gaming")]
    readonly property var week:[qsTranslate("MediaLibrary", "Mon"),qsTranslate("MediaLibrary", "Tue"),qsTranslate("MediaLibrary", "Wed"),qsTranslate("MediaLibrary", "Thu"),qsTranslate("MediaLibrary", "Fri"),qsTranslate("MediaLibrary", "Sat"),qsTranslate("MediaLibrary", "Sun")]
    readonly property real margin:p.gutter
    readonly property real room:width-2*margin
    readonly property bool small:room<774
    readonly property bool tiny:room<406
    readonly property real half:small?room:(room-36)/2
    readonly property int rowCount:Math.min(25,d.rows?.length||0)
    implicitHeight:Math.max(content.y+(content.item?.implicitHeight||0)+30,summary?0:p.keepHeight)
    MediaScene { anchors.fill:parent;story:lib.summary }
    MediaHorizon { x:6;y:65;width:parent.width-12;height:420;opacity:.53;visible:lib.summary }
    MediaButton {
        id:back;visible:!lib.summary;x:lib.margin;y:lib.p.headerBottom+8
        px:15;height:36;text:qsTranslate("MediaLibrary", "Back");symbol:"caret-left";onClicked:lib.p.back()
    }
    MediaText {
        id:caption;objectName:"mediaCaption"
        x:lib.summary?lib.margin:back.x+back.width+12;y:back.y
        width:parent.width-x-lib.margin;height:36;px:lib.summary?14:19;strong:!lib.summary
        text:lib.summary?qsTranslate("MediaLibrary", "My music  ·  ")+(lib.p.anchor||new Date().toLocaleDateString(Qt.locale(Qt.uiLanguage || "ru_RU"),"d MMMM yyyy")):lib.p.caption
        MediaHint { requested:captionHover.hovered && caption.truncated;message:caption.text }
        HoverHandler { id:captionHover }
    }
    component Selector: MediaButton {
        id:selector
        TextMetrics {
            id:measure
            font.family:Theme.family;font.pixelSize:Math.round(selector.px)
            font.weight:Font.Bold;text:selector.text
        }
        width:Math.ceil(measure.advanceWidth)+(lib.tiny?15:24)
        height:34;px:lib.tiny?13:15
    }
    Flow {
        id:periods;objectName:"mediaPeriods"
        x:lib.margin;y:back.y+42;width:lib.room;spacing:4
        Repeater {
            model:lib.p.titles
            Selector {
                required property int index
                required property string modelData
                text:modelData;chosen:index===lib.p.period;flatInk:!chosen
                onClicked:lib.p.periodAt(index)
            }
        }
    }
    MediaText {
        x:lib.margin;y:periods.y+periods.implicitHeight+4;px:14;color:lib.ink
        text:lib.p.session.collecting===false?qsTranslate("MediaLibrary", "History collection off"):lib.p.anchor?qsTranslate("MediaLibrary", "Period from ")+lib.p.anchor:""
    }
    Loader {
        id:content
        width:lib.room;x:lib.margin;y:periods.y+periods.implicitHeight+28
        sourceComponent:lib.summary?summaryBody:lib.p.mode==="rhythm"?rhythm:details
    }
    Component {
        id:summaryBody
        Item {
            implicitHeight:record.y+record.height
            Grid {
                id:overview;columns:lib.small?1:2;columnSpacing:36;rowSpacing:18
                Item {
                    width:lib.half;height:188
                    MediaText { text:qsTranslate("MediaLibrary", "Listening time");px:18;color:Theme.warm?"#e4be96":"#b9d9ed" }
                    MediaText {
                        y:24;px:70;strong:true;width:parent.width;height:88
                        text:lib.empty?"—":M.duration(lib.d.ms);fontSizeMode:Text.HorizontalFit;minimumPixelSize:26
                    }
                    Rectangle { x:parent.width*.44;y:123;height:48;width:1;color:"#7094b6c4" }
                    Repeater {
                        model:[qsTranslate("MediaLibrary", "Listened"),qsTranslate("MediaLibrary", "Unique tracks")]
                        Item {
                            required property int index
                            required property string modelData
                            x:index?parent.width*.48:0;width:parent.width*(index?.52:.41);y:112
                            MediaText { width:parent.width;text:lib.d.count?(index?lib.d.unique:lib.d.count):"—";px:33;strong:true;fontSizeMode:Text.HorizontalFit;minimumPixelSize:16 }
                            MediaText { y:43;width:parent.width;text:modelData;px:15;color:Theme.muted;wrapMode:Text.Wrap }
                        }
                    }
                }
                Item {
                    width:lib.half;height:lib.small?Math.min(width*.6,252)+24:196
                    // Only the sleeve artwork extends into the free space beside the period.
                    Item {
                        id:stack
                        width:Math.min(434,parent.width*.94);height:width*.60
                        anchors.horizontalCenter:parent.horizontalCenter
                        y:lib.small?8:parent.height-height-8
                        Repeater {
                            model:Math.min(3,lib.d.tracks?.length||0)
                            Item {
                                required property int index
                                readonly property var record:lib.d.tracks?.[index]
                                width:stack.width*(.60-.08*index);height:width;x:stack.width*.27*index;y:index*stack.width*.047
                                z:-index;rotation:index*3+4
                                Rectangle { anchors.fill:parent;radius:10;color:"#aa000000" }
                                MediaCover { anchors.fill:parent;cover:parent.record?.cover||"";curve:9 }
                                Rectangle { anchors.fill:parent;radius:9;color:"transparent";border.color:"#9fe0ffff" }
                                TapHandler { onTapped:lib.p.detail("tracks",parent.record) }
                            }
                        }
                        Rectangle { visible:!lib.empty;x:12;width:parent.width*.55;height:64;radius:8;gradient:Gradient{GradientStop{position:0;color:"#ba020910"}GradientStop{position:1;color:"transparent"}} }
                        MediaText { visible:!lib.empty;x:12;width:parent.width*.52;horizontalAlignment:Text.AlignRight;text:qsTranslate("MediaLibrary", "Most played");px:18;strong:true }
                        MediaText { visible:!lib.empty;x:12;y:26;width:parent.width*.52;horizontalAlignment:Text.AlignRight;text:lib.d.artists?.[0]?.name||lib.d.tracks?.[0]?.name||"";px:16 }
                        MediaText { visible:lib.empty;anchors.centerIn:parent;width:parent.width-24;wrapMode:Text.Wrap;px:22;text:lib.p.loading?qsTranslate("MediaLibrary", "Loading history…"):qsTranslate("MediaLibrary", "No plays in this period") }
                    }
                }
                Item {
                    width:lib.half;height:178
                    MediaButton { x:-12;flatInk:true;px:20;text:qsTranslate("MediaLibrary", "Weekly rhythm");hint:qsTranslate("MediaLibrary", "By day and hour");onClicked:lib.p.go("rhythm","tracks",qsTranslate("MediaLibrary", "Listening patterns")) }
                    MediaChart { y:52;width:parent.width;height:126;values:lib.d.weekdays||[];labels:lib.week;TapHandler { onTapped:lib.p.go("rhythm","tracks",qsTranslate("MediaLibrary", "Listening patterns")) } }
                }
                Item {
                    width:lib.half;height:186
                    Rectangle { visible:!lib.small;x:-18;y:8;width:1;height:169;color:"#406699bb" }
                    MediaButton { x:-12;flatInk:true;px:20;text:qsTranslate("MediaLibrary", "While gaming");onClicked:lib.p.go("list","games",qsTranslate("MediaLibrary", "While gaming")) }
                    MediaText { y:84;visible:!lib.d.games?.length;px:15;color:Theme.muted;width:parent.width;wrapMode:Text.Wrap;text:qsTranslate("MediaLibrary", "No confirmed gaming periods") }
                    Repeater {
                        model:Math.min(2,lib.d.games?.length||0)
                        MediaButton {
                            required property int index
                            readonly property var modelData:lib.d.games?.[index]||{}
                            y:50+index*68;width:parent.width;height:62;flatInk:true
                            MediaCover { id:game;width:Math.min(152,parent.width*.36);height:60;curve:8;cover:M.gameArt(modelData) }
                            MediaText { x:game.width+14;y:6;width:parent.width-x;px:17;strong:true;text:modelData.name||"" }
                            MediaText { x:game.width+14;y:32;px:15;color:lib.ink;text:M.duration(modelData.ms) }
                            onClicked:lib.p.detail("games",modelData)
                        }
                    }
                }
            }
            Rectangle { y:overview.implicitHeight+14;width:lib.room;height:1;color:"#406699bb" }
            Grid {
                id:history;y:overview.implicitHeight+32;columns:lib.small?1:2;columnSpacing:36;rowSpacing:12
                Item {
                    width:lib.half;height:82
                    Row {
                        id:sleeves;spacing:8
                        Repeater {
                            model:Math.min(lib.tiny?1:3,lib.d.history?.length||0)
                            MediaCover { required property int index;width:Math.min(82,lib.half*.18);curve:7;cover:lib.d.history?.[index]?.cover||"" }
                        }
                    }
                    Column {
                        x:sleeves.width+10;width:parent.width-x;anchors.verticalCenter:parent.verticalCenter;spacing:4
                        MediaText { width:parent.width;text:lib.d.history?.[0]?.name||"";px:16;strong:true;wrapMode:Text.Wrap;maximumLineCount:2 }
                        MediaText { width:parent.width;text:lib.d.history?.[0]?.artist||"";px:14;color:Theme.muted }
                    }
                }
                Row {
                    width:lib.half;height:lib.small?48:82;spacing:12
                    MediaButton { anchors.verticalCenter:parent.verticalCenter;width:(parent.width-12)/2;height:48;text:qsTranslate("MediaLibrary", "History   ›");symbol:lib.tiny?"":"clock-counter-clockwise";px:15;onClicked:lib.p.go("list","history",qsTranslate("MediaLibrary", "History")) }
                    MediaButton { objectName:"mediaYearButton";anchors.verticalCenter:parent.verticalCenter;width:(parent.width-12)/2;height:48;text:qsTranslate("MediaLibrary", "Year in review   ›");symbol:lib.tiny?"":"media-bars";px:15;onClicked:lib.p.go("year","tracks",qsTranslate("MediaLibrary", "Year in review")) }
                }
            }
            Grid {
                id:links;objectName:"mediaRankLinks"
                columns:lib.room<340?1:lib.small?2:4;y:history.y+history.implicitHeight+18;spacing:12
                Repeater {
                    model:lib.names.slice(0,3).concat([qsTranslate("MediaLibrary", "Personal records")])
                    MediaButton {
                        required property int index
                        required property string modelData
                        text:modelData;width:(lib.room-(links.columns-1)*links.spacing)/links.columns;height:44;px:15
                        symbol:index===3&&!lib.tiny?"flag":""
                        onClicked:index===3?lib.p.go("rhythm","tracks",modelData):lib.p.go("list",lib.kinds[index],modelData)
                    }
                }
            }
            MediaText {
                id:record;y:links.y+links.implicitHeight+17;width:lib.room;wrapMode:Text.Wrap
                px:15;color:Theme.muted;text:lib.d.records?.length?qsTranslate("MediaLibrary", "Top listening day   ·   ")+lib.d.records[0].date+"     "+M.duration(lib.d.records[0].ms):""
            }
        }
    }
    Component {
        id:rhythm
        Column {
            spacing:14
            MediaText { text:qsTranslate("MediaLibrary", "By weekday");px:21;strong:true }
            MediaChart { values:lib.d.weekdays||[];labels:lib.week;width:lib.room;height:144 }
            MediaText { text:qsTranslate("MediaLibrary", "By time of day");px:21;strong:true }
            MediaChart { values:lib.d.hours||[];width:lib.room;height:144 }
            Grid {
                objectName:"mediaRecords";columns:lib.small?1:2;spacing:14
                Repeater {
                    model:lib.d.records?.length||0
                    MediaButton {
                        required property int index
                        readonly property var modelData:lib.d.records?.[index]||{}
                        width:lib.small?lib.room:(lib.room-14)/2;height:54;px:lib.tiny?13:15
                        text:(modelData.period==="day"?qsTranslate("MediaLibrary", "Day"):qsTranslate("MediaLibrary", "Week"))+"  ·  "+modelData.date+"  ·  "+M.duration(modelData.ms)
                        onClicked:{lib.p.go("list","history",text);lib.p.periodAt(modelData.period==="day"?0:1,modelData.date)}
                    }
                }
            }
        }
    }
    Component {
        id:details
        Item {
            implicitHeight:rows.y+rows.height+42
            MediaText {
                width:parent.width;height:34;px:23;strong:true;fontSizeMode:Text.HorizontalFit;minimumPixelSize:13
                text:M.duration(lib.d.ms)+qsTranslate("MediaLibrary", "    ·    Listened ")+(lib.d.count||0)
            }
            Flow {
                id:filters;objectName:"mediaFilters";width:parent.width;y:46;spacing:8
                Repeater {
                    model:lib.kinds
                    Selector {
                        required property int index
                        required property string modelData
                        visible:!(modelData in lib.p.filters) && (!lib.p.filters.tracks || index>=3) && (!lib.p.filters.albums||index>=2)
                        chosen:lib.p.section===modelData;text:lib.names[index]
                        onClicked:{lib.p.section=modelData;lib.p.offset=0;lib.p.request()}
                    }
                }
            }
            MediaText { visible:!lib.d.rows?.length;y:rows.y;px:17;text:lib.p.loading?qsTranslate("MediaLibrary", "Loading…"):qsTranslate("MediaLibrary", "No entries in this period") }
            Item {
                id:rows
                y:filters.y+filters.implicitHeight+12;width:parent.width
                readonly property bool folded:width<550
                readonly property int pitch:folded?88:70
                height:lib.rowCount*pitch
                Repeater {
                    // Fixed slots keep focus, image state and geometry on refresh.
                    model:25
                    Loader {
                        id:slot
                        required property int index
                        y:index*rows.pitch;width:rows.width;height:rows.pitch-4
                        active:index<lib.rowCount
                        sourceComponent:MediaButton {
                            readonly property int index:slot.index
                            objectName:"mediaRow"+index
                            readonly property var modelData:lib.d.rows?.[index]||{}
                            readonly property real labelX:cover.x+cover.width+10
                            readonly property real labelWidth:(rows.folded?width-24:duration.x-10)-labelX
                            flatInk:true;hint:[modelData.name,modelData.artist].filter(Boolean).join(" · ")
                            MediaText { width:cover.x-3;height:parent.height;text:lib.d.section==="history"?"":((lib.d.offset||0)+index+1);px:14;color:lib.ink }
                            MediaCover { id:cover;x:lib.tiny?23:40;anchors.verticalCenter:parent.verticalCenter;width:lib.tiny?40:56;cover:modelData.cover||"" }
                            MediaText { x:parent.labelX;y:9;width:parent.labelWidth;px:17;strong:true;text:modelData.name||"" }
                            MediaText { x:parent.labelX;y:34;width:parent.labelWidth;px:14;color:Theme.muted;text:(modelData.artist||"")+(modelData.start?"   "+new Date(modelData.start).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"d MMM yyyy, HH:mm"):"")+(modelData.repeated?qsTranslate("MediaLibrary", "  ·  Repeat"):"") }
                            MediaText { id:duration;x:rows.folded?parent.labelX:parent.width-230;y:rows.folded?55:0;height:rows.folded?23:parent.height;width:rows.folded?parent.width-x-80:134;px:rows.folded?14:16;text:M.duration(modelData.ms) }
                            MediaText { x:parent.width-(rows.folded?76:90);y:duration.y;height:duration.height;width:rows.folded?64:68;px:14;text:"× "+modelData.count }
                            Glyph { visible:!(lib.p.filters.tracks&&lib.d.section==="history");x:parent.width-19;y:23;width:18;height:18;symbol:"caret-right";color:lib.ink }
                            onClicked:if(!(lib.p.filters.tracks&&lib.d.section==="history"))lib.p.detail(lib.d.section,modelData)
                        }
                    }
                }
                Row {
                    y:rows.height;spacing:8
                    MediaButton { visible:lib.p.offset>0;px:15;height:36;text:qsTranslate("MediaLibrary", "Previous");onClicked:{lib.p.offset-=25;lib.p.scrollTo();lib.p.request()} }
                    MediaButton { visible:lib.p.offset+25<lib.d.size;px:15;height:36;text:qsTranslate("MediaLibrary", "25 more");onClicked:{lib.p.offset+=25;lib.p.scrollTo();lib.p.request()} }
                }
            }
        }
    }
}
