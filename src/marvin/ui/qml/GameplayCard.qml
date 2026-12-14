import QtQuick
import QtQuick.Layouts
import "."

Rectangle {
    id: card
    property var record: ({})
    property bool overlay: false
    property bool expanded: false
    readonly property var hud: record.instrument || ({})
    readonly property bool measured: typeof record.current === "number" && typeof record.total === "number" && record.total > 0
    readonly property bool hasTotal: typeof record.total === "number" && record.total > 0
    readonly property color ink: hud.tone === "danger" ? "#ff7864" : hud.tone === "caution" ? "#ffc267" :
                                 hud.tone === "success" ? (Theme.warm ? "#aed394" : "#80d9ba") : (Theme.warm ? "#ffab55" : "#7bc9fc")
    readonly property color dim: Theme.warm ? "#aa9e8e" : "#a1b5c5"
    readonly property string digits: Qt.platform.os === "windows" ? "Bahnschrift" : Theme.family
    FontMetrics { id: heroMetrics; font: hero.font }
    implicitHeight: body.implicitHeight + 22
    radius: Theme.warm ? 5 : 10
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .28))
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Qt.tint(Theme.surface, Qt.rgba(card.ink.r,card.ink.g,card.ink.b,.09)) }
        GradientStop { position: .58; color: Theme.surface }
        GradientStop { position: 1; color: Theme.bg }
    }
    Rectangle { width: 3; height: Math.min(42,parent.height-16); y: 8; color: card.ink }
    ColumnLayout {
        id: body; x: 14; y: 10; width: parent.width-28; spacing: 6
        RowLayout {
            Layout.fillWidth: true; spacing: 6
            Glyph { symbol: "edgpt-emblem"; color: card.ink; Layout.preferredWidth: 24; Layout.preferredHeight: 17 }
            Txt { text: Theme.profile.toUpperCase(); size: 12; strong: true; color: card.ink; font.letterSpacing: 1.7 }
            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.border; Layout.leftMargin: 5; Layout.rightMargin: 5 }
            Glyph { symbol: card.hud.glyph || ""; color: card.dim; Layout.preferredWidth: 14; Layout.preferredHeight: 14 }
            Txt { text: (card.record.category_name || "").toUpperCase(); size: 11; strong: true; font.letterSpacing: 1; color: card.dim }
            Txt { visible: (card.record.grouped || 0)>1; text: "×"+(card.record.grouped || 1); size: 12; color: card.ink }
        }
        RowLayout {
            Layout.fillWidth: true; spacing: 12
            GameplayDial { Layout.preferredWidth: Math.min(92,body.width*.24); Layout.preferredHeight: 68; instrument: card.hud; ink: card.ink; current: card.record.current }
            ColumnLayout {
                Layout.fillWidth: true; spacing: 0
                Txt { Layout.fillWidth: true; text: card.record.title || ""; size: card.hud.value ? 18 : 23; strong: true
                    maximumLineCount: 2; elide: Text.ElideRight }
                RowLayout {
                    visible: !!card.hud.value; Layout.fillWidth: true; spacing: 5
                    Txt { id: hero; objectName: "gameplayHeroValue"; text: card.hud.value || ""; size: card.hud.kind==="rank" ? 25 : text.length>10 ? 25 : 36; strong:true
                        Layout.preferredWidth: Math.min(Math.ceil(heroMetrics.advanceWidth(text))+2, body.width*.58)
                        wrapMode:Text.NoWrap; fontSizeMode:Text.HorizontalFit; minimumPixelSize:15; maximumLineCount:1
                        font.family: card.digits; color: card.ink; font.letterSpacing: -.8 }
                    Txt { text: card.hud.unit || ""; size: 16; color: card.dim; Layout.alignment: Qt.AlignBaseline }
                    Txt { Layout.fillWidth:true; horizontalAlignment: Text.AlignRight; text: card.hud.caption || ""; size: 10
                        font.letterSpacing: .7; color: card.dim; elide: Text.ElideRight; maximumLineCount: 1 }
                }
                RowLayout {
                    visible: !!stateLabel.text; Layout.fillWidth: true; spacing: 5
                    Rectangle { width: 5; height: 5; rotation: card.hud.tone==="caution" ? 45 : 0; radius: card.hud.tone==="success" ? 3 : 0; color: card.ink }
                    Txt { id: stateLabel; Layout.fillWidth:true; text: card.hud.state !== card.record.title ? card.hud.state || card.record.detail || "" : card.record.detail !== card.hud.destination ? card.record.detail || "" : ""; color: Theme.text; size: 13; maximumLineCount: 2; elide: Text.ElideRight }
                }
            }
        }
        RowLayout {
            visible: !!card.hud.destination; Layout.fillWidth:true; spacing: 5
            Glyph { symbol:"flag"; color:card.ink; Layout.preferredWidth:13; Layout.preferredHeight:13 }
            Txt { text:card.hud.kind==="dock" ? qsTranslate("GameplayCard", "SYSTEM") : qsTranslate("GameplayCard", "DESTINATION"); color:card.dim; size:10; font.letterSpacing:.7 }
            Txt { text:card.hud.destination || ""; Layout.fillWidth:true; size:16; strong:true; color:card.ink; maximumLineCount:1; elide:Text.ElideRight }
        }
        Item {
            visible: card.hasTotal; Layout.fillWidth:true; implicitHeight:6
            Canvas {
                id: unknownTrack; anchors.fill:parent; visible:!card.measured
                onWidthChanged: requestPaint()
                onVisibleChanged: requestPaint()
                onPaint: {
                    const c=getContext("2d"); c.reset(); c.strokeStyle=card.dim.toString(); c.lineWidth=1;
                    for(let x=0;x<width;x+=8) { c.beginPath(); c.moveTo(x,height); c.lineTo(x+height,0); c.stroke(); }
                }
            }
            Row {
                id: rail; anchors.fill:parent; spacing:2; visible:card.measured
                readonly property int cells: Math.min(card.record.total || 1,24)
                Repeater {
                    model: rail.cells
                    Rectangle {
                        required property int index
                        height:6; width:Math.max(1,(rail.width-(rail.cells-1)*rail.spacing)/rail.cells)
                        color: card.measured ? Theme.border : "transparent"; border.width: card.measured?0:1; border.color:card.dim
                        Rectangle { height:parent.height; width: !card.measured ? 0 : parent.width*Math.max(0,Math.min(1,card.record.current/card.record.total*rail.cells-index)); color:card.ink }
                    }
                }
            }
        }
        GridLayout {
            id: readings; visible: (card.hud.readings || []).length > 0; Layout.fillWidth:true
            columns: card.hud.kind==="route" ? 3 : Math.min(2,Math.max(1,(card.hud.readings || []).length))
            uniformCellWidths:true; rowSpacing:4; columnSpacing:8; Layout.topMargin:3
            Repeater {
                model: card.hud.readings || []
                RowLayout {
                    required property var modelData; Layout.fillWidth:true; spacing:4
                    ColumnLayout { Layout.fillWidth:true; spacing:0
                        Txt { Layout.fillWidth:true; text:modelData.label===qsTranslate("GameplayCard", "Threshold") ? qsTranslate("GameplayCard", "▼ Warning threshold") : modelData.label; color:card.dim; size:11; elide:Text.ElideRight; maximumLineCount:1 }
                        Txt { Layout.fillWidth:true; text:modelData.value; size:14; strong:true; elide:Text.ElideRight; maximumLineCount:card.hud.kind==="route"?1:2 }
                    }
                }
            }
        }
        MarvinButton { visible: !card.overlay && (card.record.facts || []).length>0; variant:"link"; text:card.expanded?qsTranslate("GameplayCard", "Hide details"):qsTranslate("GameplayCard", "Information"); onClicked:card.expanded=!card.expanded }
        Repeater {
            model: !card.overlay && card.expanded ? card.record.facts || [] : []
            RowLayout { required property var modelData; Layout.fillWidth:true
                Txt { Layout.preferredWidth: Math.min(130,body.width*.4); text:modelData.label; size:13; color:card.dim }
                Txt { Layout.fillWidth:true; text:modelData.value; size:14 }
            }
        }
    }
}
