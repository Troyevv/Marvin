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
    implicitHeight:1024
    MediaScene { anchors.fill:parent;story:true }
    MediaBrand { x:64;y:30;px:20 }
    MediaButton { x:1262;y:25;text:"Моя музыка";symbol:"caret-left";onClicked:year.p.back() }
    MediaButton {
        x:66;y:106;visible:year.p.years.length>1;text:year.date+"  ›"
        onClicked:{
            let years=year.p.years
            year.p.anchor=years[(years.indexOf(Number(year.date))+1)%years.length]+"-01-01"
            year.p.chapter=0;year.p.request()
        }
    }
    MediaText {
        anchors.horizontalCenter:parent.horizontalCenter;y:55;font.letterSpacing:6;px:38
        text:({cover:"Итоги года",favorites:"Любимые",rhythm:"Ритм года",games:"Музыка в играх",empty:"Итоги года"})[year.current]
    }
    Item {
        id:stage;anchors.fill:parent
        MediaHorizon {
            x:8;y:90;width:parent.width-16;height:730;opacity:year.current==="empty"?.3:1
            skyArt:year.current==="games"?"media/flight.jpg":year.current==="rhythm"?"media/moon.jpg":""
        }
        MediaNumerals { visible:year.intro;x:172;y:75;width:1188;height:365;year:year.date }
        MediaText {
            anchors.centerIn:parent;visible:year.current==="empty";px:45
            text:year.p.loading?"Подводим итоги…":"Нет прослушиваний за "+year.date+" год"
        }
        Repeater {
            model:year.current==="empty"||year.current==="rhythm"?0:year.intro?Math.min(3,year.d.tracks?.length||0):1
            Item {
                required property int index
                property var entry:index?year.d.tracks[index]:year.main
                width:index?273:year.current==="games"?267:425;height:width
                x:index===1?238:index===2?995:year.current==="games"?610:544;y:index?376:year.intro?250:year.current==="games"?341:180
                z:3-index;rotation:index===1?7:index===2?-6:3
                Rectangle {
                    x:parent.index===1?-width*.29:width*.25;width:parent.width*.95;height:width
                    radius:width/2;color:"#08101a";border.color:"#aaa8a1"
                    Repeater {
                        model:29
                        Rectangle {
                            required property int index
                            anchors.centerIn:parent;width:parent.width-index*6;height:width;radius:width/2
                            color:"transparent";border.color:Qt.alpha(year.p.ink,.10+.08*Math.sin(index))
                        }
                    }
                }
                MediaCover { anchors.fill:parent;cover:year.current==="games"?M.gameArt(parent.entry):parent.entry?.cover||"";curve:10 }
                Rectangle { anchors.fill:parent;radius:10;border.color:"#a2b3c2";color:"transparent" }
            }
        }
        Column {
            visible:year.intro;y:693;width:parent.width;spacing:5
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:29;font.letterSpacing:3;text:"Музыка вашего "+year.date }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:92;strong:true;text:M.duration(year.d.ms) }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:1250;horizontalAlignment:Text.AlignHCenter;fontSizeMode:Text.HorizontalFit;minimumPixelSize:20;px:28;font.letterSpacing:5;text:(year.d.artists?.[0]?.name||"").toUpperCase() }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:23;color:year.p.ink;text:year.d.artists?.length?"Артист года":"" }
        }
        Column {
            visible:year.favorite || year.current==="games";y:629;spacing:12;width:parent.width
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:1200;horizontalAlignment:Text.AlignHCenter;px:62;fontSizeMode:Text.HorizontalFit;minimumPixelSize:34;strong:true;text:year.main?.name||"" }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;width:1250;horizontalAlignment:Text.AlignHCenter;px:35;fontSizeMode:Text.HorizontalFit;minimumPixelSize:23;text:year.favorite?year.main?.artist||"":M.duration(year.main?.ms)+"   ·   Время прослушивания";color:year.p.ink }
            Row {
                anchors.horizontalCenter:parent.horizontalCenter;spacing:26;visible:year.favorite&&!!year.d.albums?.length
                MediaCover { width:115;cover:year.d.albums?.[0]?.cover||"" }
                Column {
                    MediaText { px:20;text:"АЛЬБОМ ГОДА";font.letterSpacing:3 }
                    MediaText { width:Math.min(990,implicitWidth);px:37;strong:true;text:year.d.albums?.[0]?.name||"" }
                    MediaText { width:Math.min(990,implicitWidth);px:23;text:year.d.albums?.[0]?.artist||"" }
                }
            }
        }
        Column {
            visible:year.current==="rhythm";width:parent.width;y:398;spacing:15
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:86;strong:true;text:M.duration(year.d.records?.[1]?.ms) }
            MediaText { anchors.horizontalCenter:parent.horizontalCenter;px:32;text:"Самая музыкальная неделя   ·   "+(year.d.records?.[1]?.date||"") }
            MediaChart { anchors.horizontalCenter:parent.horizontalCenter;width:1150;height:228;values:year.d.months||[];labels:["Янв","Фев","Мар","Апр","Май","Июн","Июл","Авг","Сен","Окт","Ноя","Дек"] }
        }
    }
    onCurrentChanged:if(panel.preferences.mediaMotion&&panel.preferences.animations)reveal.restart()
    NumberAnimation { id:reveal;target:stage;property:"opacity";from:.3;to:1;duration:320 }
    Row {
        anchors.horizontalCenter:parent.horizontalCenter;y:932;spacing:7
        Repeater {
            model:year.chapters.length
            MediaButton { required property int index;width:45;height:38;flatInk:true;hint:"Глава "+(index+1);onClicked:year.p.chapter=index
                Rectangle { anchors.centerIn:parent;width:38;height:9;radius:5;color:Qt.alpha(year.p.ink,parent.index===year.p.chapter?1:.3) }
            }
        }
    }
    MediaButton {
        x:1246;y:909;height:65;width:245;px:26
        text:year.p.chapter+1>=year.chapters.length?"Завершить":"Далее    →"
        onClicked:if(year.p.chapter+1>=year.chapters.length)year.p.back();else year.p.chapter++
    }
}
