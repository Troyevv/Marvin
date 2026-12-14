import QtQuick
import "media.js" as M
import "."

Item {
    id:year
    required property var controller
    readonly property var p:controller
    readonly property var d:p.library
    readonly property string date:p.anchor.slice(0,4)
    readonly property var chapters:!d.count?["empty"]:["cover"].concat(d.tracks?.length?["favorites"]:[],d.records?.length?["rhythm"]:[],d.games?.length?["games"]:[])
    readonly property string current:chapters[p.chapter]||chapters[0]
    readonly property bool intro:current==="cover"
    readonly property bool favorite:current==="favorites"
    readonly property var main:current==="games"?d.games[0]:d.tracks?.[0]
    objectName:"mediaYear"
    readonly property real margin:p.gutter
    readonly property real room:width-2*margin
    readonly property bool small:room<690
    readonly property bool tiny:room<400
    readonly property real artTop:small?118:90
    readonly property real artSize:Math.min(298,room*(intro?.33:.68))
    readonly property real artBottom:artTop+(intro?Math.min(76,room*.09):0)+artSize
    implicitHeight:footer.y+footer.height+24
    MediaScene { anchors.fill:parent;story:true }
    MediaBrand { x:year.margin;y:24;px:year.tiny?10:14 }
    MediaButton { objectName:"yearReturn";x:parent.width-year.margin-width;y:16;px:14;height:36;text:qsTranslate("MediaYear", "My music");symbol:year.tiny?"":"caret-left";onClicked:year.p.back() }
    MediaButton {
        x:year.margin;y:62;px:14;height:34;visible:year.p.years.length>1;text:year.date+"  ›"
        onClicked:{
            let years=year.p.years
            year.p.anchor=years[(years.indexOf(Number(year.date))+1)%years.length]+"-01-01"
            year.p.chapter=0;year.p.request()
        }
    }
    MediaText {
        x:year.small?year.margin+96:year.margin;y:year.small?62:28
        width:year.room-(year.small?96:0);height:34;horizontalAlignment:Text.AlignHCenter
        font.letterSpacing:year.tiny?1:3;px:24;fontSizeMode:Text.HorizontalFit;minimumPixelSize:13
        text:({cover:qsTranslate("MediaYear", "Year in review"),favorites:qsTranslate("MediaYear", "Favourites"),rhythm:qsTranslate("MediaYear", "Yearly rhythm"),games:qsTranslate("MediaYear", "Music in games"),empty:qsTranslate("MediaYear", "Year in review")})[year.current]
    }
    Item {
        id:stage;anchors.fill:parent
        MediaHorizon {
            x:8;y:year.artTop;width:parent.width-16;height:year.artSize+186;opacity:year.current==="empty"?.3:1
            skyArt:year.current==="games"?"media/flight.jpg":year.current==="rhythm"?"media/moon.jpg":""
        }
        MediaNumerals { visible:year.intro;anchors.horizontalCenter:parent.horizontalCenter;y:year.artTop-22;width:Math.min(900,year.room);height:width*.31;year:year.date }
        MediaText {
            anchors.centerIn:parent;width:year.room;wrapMode:Text.Wrap;horizontalAlignment:Text.AlignHCenter;visible:year.current==="empty";px:28
            text:year.p.loading?qsTranslate("MediaYear", "Preparing your review…"):qsTranslate("MediaYear", "No plays in ")+year.date+qsTranslate("MediaYear", " year")
        }
        Repeater {
            model:year.current==="empty"||year.current==="rhythm"?0:year.intro?Math.min(3,year.d.tracks?.length||0):1
            Item {
                required property int index
                property var entry:index?year.d.tracks[index]:year.main
                width:year.artSize*(index?.64:year.current==="games"?.68:1);height:width
                x:(parent.width-width)/2+(index===1?-.91:index===2?.91:0)*year.artSize
                y:year.artBottom-height-(index?.06*year.artSize:0)
                z:3-index;rotation:index===1?7:index===2?-6:3
                Rectangle {
                    x:parent.index===1?-width*.29:width*.25;width:parent.width*.95;height:width
                    radius:width/2;color:"#08101a";border.color:"#aaa8a1"
                    Repeater {
                        model:29
                        Rectangle {
                            required property int index
                            anchors.centerIn:parent;width:parent.width*(1-index*.025);height:width;radius:width/2
                            color:"transparent";border.color:Qt.alpha(year.p.ink,.10+.08*Math.sin(index))
                        }
                    }
                }
                MediaCover { anchors.fill:parent;cover:year.current==="games"?M.gameArt(parent.entry):parent.entry?.cover||"";curve:10 }
                Rectangle { anchors.fill:parent;radius:10;border.color:"#a2b3c2";color:"transparent" }
            }
        }
        Column {
            id:introInfo;visible:year.intro;y:year.artBottom+18;width:parent.width;spacing:4
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:17;font.letterSpacing:2;text:qsTranslate("MediaYear", "Your music in ")+year.date }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;height:76;horizontalAlignment:Text.AlignHCenter;px:60;fontSizeMode:Text.HorizontalFit;minimumPixelSize:20;strong:true;text:M.duration(year.d.ms) }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;horizontalAlignment:Text.AlignHCenter;fontSizeMode:Text.HorizontalFit;minimumPixelSize:14;px:19;font.letterSpacing:3;text:(year.d.artists?.[0]?.name||"").toUpperCase() }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:15;color:year.p.ink;text:year.d.artists?.length?qsTranslate("MediaYear", "Artist of the year"):"" }
        }
        Column {
            id:favoriteInfo;visible:year.favorite || year.current==="games";y:year.artBottom+24;spacing:10;width:parent.width
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;horizontalAlignment:Text.AlignHCenter;px:40;fontSizeMode:Text.HorizontalFit;minimumPixelSize:20;strong:true;text:year.main?.name||"" }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;horizontalAlignment:Text.AlignHCenter;px:22;fontSizeMode:Text.HorizontalFit;minimumPixelSize:14;text:year.favorite?year.main?.artist||"":M.duration(year.main?.ms)+qsTranslate("MediaYear", "   ·   Listening time");color:year.p.ink }
            Row {
                anchors.horizontalCenter:parent.horizontalCenter;spacing:16;visible:year.favorite&&!!year.d.albums?.length
                MediaCover { width:76;cover:year.d.albums?.[0]?.cover||"" }
                Column {
                    MediaText { px:13;text:qsTranslate("MediaYear", "ALBUM OF THE YEAR");font.letterSpacing:2 }
                    MediaText { width:Math.min(year.room-92,implicitWidth);px:23;strong:true;text:year.d.albums?.[0]?.name||"" }
                    MediaText { width:Math.min(year.room-92,implicitWidth);px:15;text:year.d.albums?.[0]?.artist||"" }
                }
            }
        }
        Column {
            id:rhythmInfo;visible:year.current==="rhythm";width:parent.width;y:year.artTop+108;spacing:12
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;horizontalAlignment:Text.AlignHCenter;fontSizeMode:Text.HorizontalFit;minimumPixelSize:20;px:55;strong:true;text:M.duration(year.d.records?.[1]?.ms) }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:year.room;horizontalAlignment:Text.AlignHCenter;wrapMode:Text.Wrap;px:20;text:qsTranslate("MediaYear", "Top listening week   ·   ")+(year.d.records?.[1]?.date||"") }
            MediaChart { anchors.horizontalCenter:parent.horizontalCenter;width:Math.min(960,year.room);height:164;values:year.d.months||[];labels:[qsTranslate("MediaYear", "Jan"),qsTranslate("MediaYear", "Feb"),qsTranslate("MediaYear", "Mar"),qsTranslate("MediaYear", "Apr"),qsTranslate("MediaYear", "May"),qsTranslate("MediaYear", "Jun"),qsTranslate("MediaYear", "Jul"),qsTranslate("MediaYear", "Aug"),qsTranslate("MediaYear", "Sep"),qsTranslate("MediaYear", "Oct"),qsTranslate("MediaYear", "Nov"),qsTranslate("MediaYear", "Dec")] }
        }
    }
    onCurrentChanged:if(panel.preferences.mediaMotion&&panel.preferences.animations)reveal.restart()
    NumberAnimation { id:reveal;target:stage;property:"opacity";from:.3;to:1;duration:320 }
    Item {
        id:footer;objectName:"mediaYearFooter"
        readonly property real dataBottom:Math.max(introInfo.visible?introInfo.y+introInfo.implicitHeight:0,
            favoriteInfo.visible?favoriteInfo.y+favoriteInfo.implicitHeight:0,rhythmInfo.visible?rhythmInfo.y+rhythmInfo.implicitHeight:0)
        x:year.margin;width:year.room;height:40;y:Math.max(year.artTop+330,dataBottom+24)
        Row {
            x:year.small?0:(parent.width-width)/2;spacing:4
            Repeater {
                model:year.chapters.length
                MediaButton { required property int index;width:year.tiny?23:32;height:40;flatInk:true;hint:qsTranslate("MediaYear", "Chapter ")+(index+1);onClicked:year.p.chapter=index
                    Rectangle { anchors.centerIn:parent;width:parent.width-3;height:6;radius:3;color:Qt.alpha(year.p.ink,parent.index===year.p.chapter?1:.3) }
                }
            }
        }
        MediaButton {
            objectName:"mediaYearNext";anchors.right:parent.right;height:40;width:year.tiny?117:160;px:16
            text:year.p.chapter+1>=year.chapters.length?qsTranslate("MediaYear", "Finish"):qsTranslate("MediaYear", "Next    →")
            onClicked:if(year.p.chapter+1>=year.chapters.length)year.p.back();else year.p.chapter++
        }
    }
}
