import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

RowLayout {
    id:root
    required property var host
    readonly property bool small:host.small
    readonly property bool favorites:host.shelf==="favorite"
    readonly property var dataSet:panel.stations.libraryState
    readonly property var rows:dataSet.items||[]
    readonly property var note:rows[list.currentIndex]||({})
    readonly property var filters:note.filters||({})
    readonly property string here:host.flight.system||qsTranslate("FlightLibrary", "unknown")
    property bool deleting:false
    spacing:small?6:10
    onNoteChanged:{deleting=false;details.contentY=0}
    function title(row){
        if(row.name)return row.name
        const q=row.filters||{}
        if(q.system)return qsTranslate("FlightLibrary", "Atlas · ")+(q.system.name||(q.system.system_address?"#"+q.system.system_address:qsTranslate("FlightLibrary", "Current system")))
        if(q.module)return qsTranslate("FlightLibrary", "Module · ")+host.moduleTitle(q.module)
        if(q.ship)return qsTranslate("FlightLibrary", "Ship · ")+q.ship
        const text=(q.services||[]).map(k=>host.services[k])
        if(q.trader)text.unshift(host.traders[q.trader]+qsTranslate("FlightLibrary", " trader"))
        return text.join(" + ")||qsTranslate("FlightLibrary", "Station search")
    }
    function anchor(row){
        const f=row.filters
        if(f.system && (f.system.name||f.system.system_address))return f.system.name?qsTranslate("FlightLibrary", "By name"):qsTranslate("FlightLibrary", "By system address")
        return f.origin?qsTranslate("FlightLibrary", "Manual · ")+f.origin:qsTranslate("FlightLibrary", "Auto · ")+(row.anchor||qsTranslate("FlightLibrary", "unknown"))
    }
    function limits(f){
        return [f.max_ly!=null?qsTranslate("FlightLibrary", "to ")+f.max_ly+qsTranslate("FlightLibrary", " ly"):"",f.max_ls!=null?qsTranslate("FlightLibrary", "to ")+f.max_ls+qsTranslate("FlightLibrary", " ls"):""].filter(Boolean).join("  /  ")
    }
    function detailLines(){
        const f=filters, a=f.system
        if(!note.key)return []
        let lines=[]
        if(favorites)lines.push(note.system+" · "+note.source,qsTranslate("FlightLibrary", "Snapshot · ")+host.stamp(note.source_time),title({filters:f}))
        lines.push(qsTranslate("FlightLibrary", "Reference · ")+anchor(note))
        if(!f.origin && !(a && (a.name||a.system_address)) && note.anchor!==here)lines.push(qsTranslate("FlightLibrary", "Now · ")+here)
        if(!a){
            lines.push(qsTranslate("FlightLibrary", "Pad · ")+(f.pad==="auto"?qsTranslate("FlightLibrary", "Auto (")+(host.page.ship_pad||"?")+")":f.pad))
            lines.push(limits(f)||qsTranslate("FlightLibrary", "Any distance"))
            lines.push(qsTranslate("FlightLibrary", "Sort · ")+(f.sort==="arrival_ls"?qsTranslate("FlightLibrary", "To station"):qsTranslate("FlightLibrary", "To system")))
        }else{
            if(a.body_type)lines.push(({star:qsTranslate("FlightLibrary", "Stars"),planet:qsTranslate("FlightLibrary", "Planets"),moon:qsTranslate("FlightLibrary", "Moons")})[a.body_type])
            if(a.body_name||a.body_id)lines.push(a.body_name||qsTranslate("FlightLibrary", "Body # ")+a.body_id)
        }
        if(!favorites)lines.push(qsTranslate("FlightLibrary", "Saved · ")+host.stamp(note.updated))
        return lines
    }
    component Line:Txt {
        size:root.small?13:15;color:FlightTheme.paper
        maximumLineCount:1;elide:Text.ElideRight;wrapMode:Text.NoWrap
    }
    component Action:FlightButton {
        typeSize:root.small?13:14;leftPadding:6;rightPadding:6
        implicitWidth:contentItem.implicitWidth+16;implicitHeight:root.small?30:35
    }
    FlightFrame {
        Layout.fillWidth:true;Layout.fillHeight:true
        ColumnLayout {
            anchors.fill:parent;anchors.margins:root.small?9:16;spacing:root.small?6:10
            RowLayout {
                Layout.fillWidth:true
                Line {text:root.favorites?qsTranslate("FlightLibrary", "SAVED STATIONS"):qsTranslate("FlightLibrary", "RECENT SEARCHES");color:FlightTheme.bright;font.letterSpacing:1;Layout.fillWidth:true}
                Action {visible:!!root.dataSet.offset;text:qsTranslate("FlightLibrary", "Back");onClicked:panel.stations.browse(root.host.shelf,root.dataSet.offset-20,"")}
                Action {visible:!!root.dataSet.more;text:qsTranslate("FlightLibrary", "Next");onClicked:panel.stations.browse(root.host.shelf,root.dataSet.offset+20,"")}
            }
            ListView {
                id:list;objectName:"libraryList"
                Layout.fillWidth:true;Layout.fillHeight:true;clip:true
                spacing:root.small?6:10;model:root.rows
                boundsBehavior:Flickable.StopAtBounds
                activeFocusOnTab:true
                ScrollBar.vertical:MarvinScrollBar{}
                delegate:FlightFrame {
                    id:tile
                    required property int index
                    required property var modelData
                    readonly property bool last:modelData.kind==="last"
                    width:list.width-10;height:root.small?72:94
                    prominent:ListView.isCurrentItem;lit:tap.containsMouse;focused:list.activeFocus && prominent
                    objectName:"libraryEntry"+index
                    MouseArea {id:tap;anchors.fill:parent;hoverEnabled:true;onClicked:{list.currentIndex=tile.index;list.forceActiveFocus()}}
                    RowLayout {
                        anchors.fill:parent;anchors.margins:root.small?9:14;spacing:root.small?8:16
                        StationArt {visible:root.favorites;kind:tile.modelData.port_type||"";Layout.preferredWidth:root.small?65:112;Layout.fillHeight:true}
                        Glyph {visible:!root.favorites;symbol:tile.modelData.filters.system?"book-open":"clock";color:FlightTheme.bright;Layout.preferredWidth:root.small?24:34;Layout.preferredHeight:width}
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:4
                            Line {text:root.title(tile.modelData);strong:true;size:root.small?16:21;Layout.fillWidth:true}
                            Line {text:root.favorites?tile.modelData.system+" · "+tile.modelData.source:
                                [root.anchor(tile.modelData),root.limits(tile.modelData.filters)].filter(Boolean).join("  /  ")
                                color:FlightTheme.muted;Layout.fillWidth:true}
                        }
                        Line {text:tile.last?qsTranslate("FlightLibrary", "LAST TARGET"):root.host.stamp(tile.modelData.updated).slice(0,root.small?10:20);size:root.small?12:14;color:FlightTheme.bright}
                    }
                }
            }
        }
        ColumnLayout {
            anchors.centerIn:parent;width:parent.width*.85;visible:!root.rows.length;spacing:14
            Glyph {symbol:root.favorites?"station-star":"clock";color:FlightTheme.bright;Layout.preferredWidth:38;Layout.preferredHeight:38;Layout.alignment:Qt.AlignHCenter}
            Txt {
                objectName:"libraryEmpty";Layout.fillWidth:true;horizontalAlignment:Text.AlignHCenter;size:root.small?16:21;color:FlightTheme.paper
                text:root.dataSet.phase==="error"?qsTranslate("FlightLibrary", "Could not open entries. Check EDGPT profile."):
                    root.dataSet.phase!=="done"?qsTranslate("FlightLibrary", "Reading notebook…"):root.favorites?qsTranslate("FlightLibrary", "Select the star in station details to save it here."):qsTranslate("FlightLibrary", "Your last 30 station and system searches will appear here.")
            }
            Action {visible:root.dataSet.phase==="error";text:qsTranslate("FlightLibrary", "Retry");Layout.alignment:Qt.AlignHCenter;onClicked:root.host.browse(root.host.shelf)}
        }
    }
    FlightFrame {
        visible:!!root.note.key;Layout.preferredWidth:root.small?root.width*.38:Math.min(450,root.width*.31);Layout.fillHeight:true
        ColumnLayout {
            anchors.fill:parent;anchors.margins:root.small?10:16;spacing:root.small?6:11
            Line {text:root.favorites?qsTranslate("FlightLibrary", "DESTINATION DATA"):qsTranslate("FlightLibrary", "SEARCH OPTIONS");color:FlightTheme.bright;font.letterSpacing:1;Layout.fillWidth:true}
            Flickable {
                id:details;Layout.fillWidth:true;Layout.fillHeight:true;Layout.minimumHeight:0
                clip:true;contentWidth:width;contentHeight:body.implicitHeight;boundsBehavior:Flickable.StopAtBounds
                ScrollBar.vertical:MarvinScrollBar{}
                ColumnLayout {
                    id:body;width:parent.width-9;spacing:root.small?5:9
                    StationArt {visible:root.favorites && !root.small;sky:true;kind:root.note.port_type||"";Layout.fillWidth:true;Layout.preferredHeight:Math.min(170,root.height*.23)}
                    Txt {objectName:"libraryTitle";text:root.title(root.note);size:root.small?18:24;strong:true;Layout.fillWidth:true;color:FlightTheme.paper;wrapMode:Text.Wrap}
                    Repeater {
                        model:root.detailLines()
                        ColumnLayout {
                            required property string modelData
                            Layout.fillWidth:true
                            Rectangle {Layout.fillWidth:true;height:1;color:FlightTheme.edge}
                            Txt {text:parent.modelData;color:FlightTheme.muted;size:root.small?13:15;Layout.fillWidth:true;wrapMode:Text.Wrap}
                        }
                    }
                }
            }
            Txt {Layout.fillWidth:true;color:root.deleting?FlightTheme.caution:FlightTheme.good;size:root.small?13:14
                text:root.deleting?qsTranslate("FlightLibrary", "Delete entry? Active guidance will continue."):qsTranslate("FlightLibrary", "Local · No Spansh query")}
            Flow {
                visible:!root.deleting;Layout.fillWidth:true;spacing:4;Layout.preferredHeight:implicitHeight
                Action {objectName:"libraryAtlas";visible:root.favorites;text:qsTranslate("FlightLibrary", "Atlas");onClicked:root.host.showAtlas({name:root.note.system,system_address:root.note.system_address},true)}
                Action {objectName:"librarySearch";visible:root.favorites;text:qsTranslate("FlightLibrary", "Search");onClicked:root.host.reopen(root.note,false)}
                Action {objectName:"libraryRemove";glyph:"trash";hint:root.note.kind==="last"?qsTranslate("FlightLibrary", "Forget target"):root.favorites?qsTranslate("FlightLibrary", "Remove from favourites"):qsTranslate("FlightLibrary", "Remove from history");text:root.note.kind==="last"?qsTranslate("FlightLibrary", "Forget target"):"";onClicked:root.deleting=true}
            }
            RowLayout {
                visible:root.deleting
                Action {text:qsTranslate("FlightLibrary", "Cancel");onClicked:root.deleting=false}
                Action {objectName:"libraryDelete";text:qsTranslate("FlightLibrary", "Delete");onClicked:panel.stations.browse(root.host.shelf,root.dataSet.offset,root.note.key)}
            }
            Action {objectName:"libraryOpen";visible:!root.deleting;Layout.fillWidth:true;selected:true
                text:root.favorites?qsTranslate("FlightLibrary", "Check station"):qsTranslate("FlightLibrary", "Restore search");onClicked:root.host.reopen(root.note,root.favorites)}
        }
    }
}
