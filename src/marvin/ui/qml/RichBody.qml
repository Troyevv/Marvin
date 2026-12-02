import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Flickable {
    id: view
    property string markdown: ""
    property int textSize: 16
    property var rich: ({})
    property string streamDetail: ""
    property string messageKey: ""
    property bool animateDelivery: false
    property bool presented: true
    property real revealClock: 0
    readonly property real revealFraction: !animateDelivery ? 1 : presented ? revealClock : 0
    function startReveal() {
        reveal.stop();
        if (presented && animateDelivery) reveal.restart();
    }
    onPresentedChanged: startReveal()
    onAnimateDeliveryChanged: startReveal()
    NumberAnimation {
        id: reveal
        target: view; property: "revealClock"; from: 0; to: 1
        duration: Math.min(1550, 620 + 100 * view.blocks.length)
        easing.type: Easing.Linear
    }
    readonly property var blocks: panel.responseBlocks(rich, markdown)
    property var readingAnchor: null
    function rememberReadingPosition() {
        let index = 0;
        for (let i = 1; i < delegates.count; i++) {
            if (delegates.itemAt(i).y > contentY) break;
            index = i;
        }
        readingAnchor = {index:index, offset:contentY - (delegates.itemAt(index)?.y || 0),
                         bottom:contentHeight > height && atYEnd};
    }
    function restoreReadingPosition() {
        if (!readingAnchor || dragging) { readingAnchor = null; return; }
        blocksColumn.ensurePolished();
        const anchor = readingAnchor;
        readingAnchor = null;
        const limit = Math.max(0, contentHeight - height);
        contentY = anchor.bottom ? limit : Math.min(limit, Math.max(0,
            (delegates.itemAt(anchor.index)?.y || 0) + anchor.offset));
    }
    Connections {
        target: panel
        function onAnswerWillUpdate(mid) {
            if (mid === view.messageKey) view.rememberReadingPosition();
        }
        function onMessageChanged() { if (view.readingAnchor) Qt.callLater(view.restoreReadingPosition); }
    }
    onMessageKeyChanged: { readingAnchor = null; contentY = 0; }
    readonly property real naturalHeight: Math.ceil(blocksColumn.implicitHeight) + 4
    contentWidth: width
    contentHeight: naturalHeight
    boundsBehavior: Flickable.StopAtBounds
    clip: true
    // Isolate vector render nodes inside the viewport during flicks and window resizes.
    layer.enabled: !!rich.blocks?.some(b => b.type === "chart")
    layer.smooth: true
    onMarkdownChanged: if (!messageKey) contentY = 0
    WheelHandler {
        target: null
        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
        onWheel: event => {
            const horizontal = event.pixelDelta.x || event.angleDelta.x;
            const vertical = event.pixelDelta.y || event.angleDelta.y;
            const previous = view.contentY;
            if (Math.abs(horizontal) > Math.abs(vertical) || !vertical) {
                event.accepted = false;
                return;
            }
            view.cancelFlick();
            const delta = event.pixelDelta.y || event.angleDelta.y / 120 * 3 * view.textSize;
            view.contentY = Math.max(view.originY, Math.min(view.originY + Math.max(0, view.contentHeight - view.height), previous - delta));
            event.accepted = previous !== view.contentY;
        }
    }
    ScrollBar.vertical: MarvinScrollBar {}
    component Formatted: TextEdit {
        readOnly: true
        selectByMouse: true
        persistentSelection: true
        color: Theme.text
        font.family: Theme.family
        font.pixelSize: view.textSize
        textFormat: TextEdit.RichText
        wrapMode: TextEdit.Wrap
        selectionColor: Theme.highlight
        onLinkActivated: link => panel.link(link)
    }
    ColumnLayout {
        id: blocksColumn
        width: Math.max(1, view.width - 9)
        spacing: view.rich.version === 1 ? 18 : 11
        Repeater {
            id: delegates
            model: view.blocks.length
            Loader {
                id: block
                objectName: "responseBlock-" + index
                required property int index
                readonly property var modelData: view.blocks[index] || ({})
                Layout.fillWidth: true
                Layout.preferredHeight: item ? item.implicitHeight : 0
                sourceComponent: ({
                                      chart: chartBlock, metrics: structured, progress: structured, status: structured,
                                      steps: structured, comparison: structured, divider: ruleBlock,
                                      table: tableBlock,
                                      code: codeBlock,
                                      quote: quoteBlock,
                                      rule: ruleBlock
                                  })[modelData.type] || textBlock
                Component {
                    id: chartBlock
                    ResponseChart {
                        dataBlock: block.modelData; textSize: view.textSize
                        paintPlot: view.visible && !!view.Window.window?.visible
                                   && block.y < view.contentY + view.height + 160
                                   && block.y + block.height > view.contentY - 160
                    }
                }
                Component { id: structured; ResponseFacts { dataBlock: block.modelData; textSize: view.textSize } }
                readonly property real part: Math.max(0, Math.min(1, view.revealFraction * delegates.count - index))
                opacity: part === 0 ? 0 : modelData.html && ["text","heading"].includes(modelData.type) ? 1 : part
                Component {
                    id: textBlock
                    Formatted {
                        id: paragraph
                        // Reveal the laid-out document without truncating markup or changing geometry.
                        readonly property bool partial: block.part > 0 && block.part < 1
                        readonly property int cut: Math.floor(length * block.part)
                        readonly property rect cursorAtCut: partial ? positionToRectangle(cut) : Qt.rect(0,0,0,0)
                        Rectangle {
                            visible: paragraph.partial
                            x: paragraph.isRightToLeft(0, paragraph.length) ? 0 : paragraph.cursorAtCut.x
                            y: paragraph.cursorAtCut.y
                            width: paragraph.isRightToLeft(0, paragraph.length) ? paragraph.cursorAtCut.x : paragraph.width - x
                            height: paragraph.cursorAtCut.height; color: Theme.surface
                        }
                        Rectangle {
                            visible: paragraph.partial
                            y: paragraph.cursorAtCut.y + paragraph.cursorAtCut.height
                            width: paragraph.width; height: Math.max(0, paragraph.height - y); color: Theme.surface
                        }
                        text: block.modelData.html || ""
                        font.pixelSize: block.modelData.type === "heading" ? view.textSize + Math.max(2, 12 - block.modelData.level * 3) : view.textSize
                        font.weight: block.modelData.type === "heading" ? Font.DemiBold : Font.Normal
                    }
                }
                Component {
                    id: ruleBlock
                    Rectangle {
                        implicitHeight: 1
                        color: Theme.border
                    }
                }
                Component {
                    id: quoteBlock
                    Rectangle {
                        color: Theme.raised
                        radius: 5
                        implicitHeight: quote.implicitHeight + 20
                        Rectangle {
                            width: 3
                            anchors.left: parent.left
                            height: parent.height
                            radius: 2
                            color: Theme.blue
                        }
                        Formatted {
                            id: quote
                            x: 14
                            y: 10
                            width: parent.width - 26
                            color: Theme.text
                            text: block.modelData.html
                        }
                    }
                }
                Component {
                    id: codeBlock
                    Rectangle {
                        color: Theme.bg
                        border.width: 0
                        radius: 7
                        implicitHeight: code.implicitHeight + 55
                        RowLayout {
                            x: 12
                            y: 4
                            width: parent.width - 24
                            height: 28
                            Txt {
                                text: block.modelData.language || "Код"
                                size: 13
                                color: Theme.muted
                                Layout.fillWidth: true
                            }
                            MarvinButton {
                                glyph: "copy"
                                hint: "Скопировать код"
                                variant: "link"
                                onClicked: panel.copy(block.modelData.text)
                            }
                        }
                        Flickable {
                            x: 12
                            y: 34
                            width: parent.width - 24
                            height: parent.height - y - 5
                            contentWidth: Math.max(width, code.implicitWidth)
                            contentHeight: code.implicitHeight
                            clip: true
                            flickableDirection: Flickable.HorizontalFlick
                            boundsBehavior: Flickable.StopAtBounds
                            TextEdit {
                                id: code
                                textFormat: TextEdit.RichText
                                text: block.modelData.highlight || ""
                                wrapMode: TextEdit.NoWrap
                                color: Theme.text
                                readOnly: true
                                selectByMouse: true
                                font.family: Qt.platform.os === "windows" ? "Consolas" : "DejaVu Sans Mono"
                                font.pixelSize: view.textSize
                            }
                            ScrollBar.horizontal: MarvinScrollBar {
                                policy: parent.contentWidth > parent.width ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                            }
                        }
                    }
                }
                Component {
                    id: tableBlock
                    ColumnLayout {
                        spacing: 4
                        MarvinButton {
                            text: "Скопировать таблицу"; glyph: "copy"; variant: "link"; typeSize: 12
                            Layout.alignment: Qt.AlignRight
                            onClicked: panel.copy(block.modelData.tsv || "")
                        }
                        Flickable {
                        Layout.fillWidth: true
                        id: table
                        property var rows: block.modelData.rows
                        FontMetrics { id: cellMeasure; font.family: Theme.family; font.pixelSize: view.textSize }
                        readonly property var cellWidths: {
                            const n = rows?.[0]?.length || 0;
                            if (!n) return [];
                            const minimum = Math.max(74, view.textSize * 4.5);
                            const desired = rows[0].map((_, i) => Math.min(340, Math.max(minimum, ...rows.map(row =>
                                cellMeasure.advanceWidth(String(row[i] ?? "").replace(/<[^>]*>/g, "")) + 24))));
                            const sum = desired.reduce((a,b)=>a+b,0);
                            const extra = Math.max(0,width - sum) / n;
                            const flex = Math.max(0,Math.min(1,(width - n * minimum) / Math.max(1,sum - n * minimum)));
                            return desired.map(w => minimum + (w-minimum) * flex + extra);
                        }
                        readonly property var numericColumns: (rows?.[0] || []).map((_,i) => rows.length>1 && rows.slice(1).every(row => row[i]==="—" || /^[-+−]?[\d.,\s%]+$/.test(row[i])))
                        contentWidth: Math.max(width, cellWidths.reduce((a,b)=>a+b,0))
                        contentHeight: tableRows.implicitHeight
                        implicitHeight: contentHeight + (contentWidth > width ? 10 : 0)
                        clip: true
                        boundsBehavior: Flickable.StopAtBounds
                        flickableDirection: Flickable.HorizontalFlick
                        Column {
                            id: tableRows
                            spacing: 0
                            Repeater {
                                model: table.rows
                                RowLayout {
                                    id: tr
                                    required property int index
                                    required property var modelData
                                    spacing: 0
                                    Repeater {
                                        model: tr.modelData
                                        Rectangle {
                                            required property string modelData
                                            required property int index
                                            Layout.preferredWidth: table.cellWidths[index] || 74
                                            Layout.fillHeight: true
                                            implicitHeight: cell.implicitHeight + (tr.index === 0 ? 18 : 21)
                                            color: tr.index === 0 ? Theme.raised : tr.index % 2 ? "transparent" : Qt.rgba(Theme.blue.r,Theme.blue.g,Theme.blue.b,.035)
                                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height:1; color:Theme.border; opacity:.65 }
                                            Formatted {
                                                id: cell
                                                x: 12
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: parent.width - 24
                                                font.weight: tr.index === 0 ? Font.DemiBold : Font.Normal
                                                font.pixelSize: tr.index === 0 ? Math.max(14, view.textSize - 1) : view.textSize
                                                horizontalAlignment: table.numericColumns[parent.index] ? TextEdit.AlignRight : TextEdit.AlignLeft
                                                text: parent.modelData
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        ScrollBar.horizontal: MarvinScrollBar {
                            policy: table.contentWidth > table.width ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                        }
                        }
                    }
                }
            }
        }
        Notice {
            visible: !!view.streamDetail
            Layout.fillWidth: true
            message: view.streamDetail
        }
    }
}
