import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Flickable {
    id: view
    property string markdown: ""
    property int textSize: 16
    property string typeface: Theme.family
    property bool compact: false
    property bool allowLinks: true
    property bool includeMarkdown: false
    property var dotRequest: null
    property var rich: ({})
    property string streamDetail: ""
    property string messageKey: ""
    property bool animateDelivery: false
    property bool presented: true
    property bool liveDelivery: false
    property bool resumed: false
    readonly property bool revealing: sequence.pending
    function revealAll() { sequence.revealAll(); }
    TypingSequence {
        id: sequence
        messageKey: view.liveDelivery ? view.messageKey : ""
        blocks: view.blocks; presented: view.presented; effect: view.animateDelivery
        speed: panel.preferences.typingSpeed; resumed: view.resumed
    }
    function colorLinks(html) {
        return html && html.includes("<a ") ? '<style>a { color: ' + Theme.blue + '; }</style>' + html : html;
    }
    readonly property var blocks: {
        if (dotRequest?.id) return panel.dotResponseBlocks(rich, markdown, dotRequest)
        if (includeMarkdown && markdown && rich.blocks?.length)
            return panel.responseBlocks({}, markdown).concat(panel.responseBlocks(rich, ""))
        return panel.responseBlocks(rich, markdown)
    }
    property var readingAnchor: null
    property bool followEnd: false
    function keepEnd() {
        if (followEnd && !moving && !readingAnchor)
            contentY = Math.max(originY, originY + contentHeight - height);
    }
    onContentHeightChanged: if (followEnd) Qt.callLater(keepEnd)
    onHeightChanged: if (followEnd) Qt.callLater(keepEnd)
    onMovementStarted: followEnd = false
    function rememberReadingPosition() {
        let index = 0;
        for (let i = 1; i < delegates.count; i++) {
            if (delegates.itemAt(i).y > contentY) break;
            index = i;
        }
        followEnd = contentHeight > height && atYEnd;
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
    onMessageKeyChanged: { readingAnchor = null; followEnd = false; contentY = 0; }
    readonly property real naturalHeight: {
        const full = Math.ceil(blocksColumn.implicitHeight) + 4;
        if (!revealing) return full;
        // A changed earlier block must never hide already displayed later paragraphs.
        const revision = sequence.tick;
        for (let i = sequence.entries.length - 1; i >= 0; --i) {
            const row = delegates.itemAt(i);
            if (row && row.part > 0) return Math.min(full, Math.ceil(row.y + row.visibleExtent) + 4);
        }
        return Math.min(full, textSize * 1.45);
    }
    contentWidth: width
    contentHeight: naturalHeight
    boundsBehavior: Flickable.StopAtBounds
    clip: true
    // Isolate vector render nodes inside the viewport during flicks and window resizes.
    layer.enabled: interactive && !!rich.blocks?.some(b => b.type === "chart")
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
            view.followEnd = false;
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
        font.family: view.typeface
        font.pixelSize: view.textSize
        textFormat: TextEdit.RichText
        wrapMode: TextEdit.Wrap
        selectionColor: Theme.highlight
        onLinkActivated: link => { if (view.allowLinks) panel.link(link) }
    }
    component TypedText: Formatted {
        id: paragraph
        required property real fraction
        required property int cursor
        property color mask: Theme.surface
        readonly property bool partial: fraction > 0 && fraction < 1
        readonly property int safeCursor: Math.min(length, Math.max(0, cursor))
        readonly property rect cursorRect: partial && length ? positionToRectangle(safeCursor) : Qt.rect(0, 0, 0, 0)
        readonly property bool rtl: partial && safeCursor < length && isRightToLeft(safeCursor, safeCursor + 1)
        readonly property real revealedHeight: partial ? cursorRect.y + cursorRect.height : implicitHeight
        Rectangle {
            visible: paragraph.partial
            x: paragraph.rtl ? 0 : paragraph.cursorRect.x
            y: paragraph.cursorRect.y
            width: paragraph.rtl ? paragraph.cursorRect.x : Math.max(0, Math.max(paragraph.width, paragraph.contentWidth) - x)
            height: paragraph.cursorRect.height; color: paragraph.mask
        }
        Rectangle {
            visible: paragraph.partial
            y: paragraph.cursorRect.y + paragraph.cursorRect.height
            width: Math.max(paragraph.width, paragraph.contentWidth)
            height: Math.max(0, paragraph.height - y); color: paragraph.mask
        }
    }
    ColumnLayout {
        id: blocksColumn
        width: Math.max(1, view.width - 9)
        spacing: view.compact ? 10 : view.rich.version === 1 ? 18 : 11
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
                        objectName: "richChart-" + block.index
                        // Inline documents scroll in the outer page. Isolate this plot's
                        // vector nodes without allocating a texture for the entire article.
                        layer.enabled: !view.interactive
                        layer.smooth: true
                        dataBlock: block.modelData; textSize: view.textSize
                        paintPlot: view.visible && !!view.Window.window?.visible
                                   && block.y < view.contentY + view.height + 160
                                   && block.y + block.height > view.contentY - 160
                    }
                }
                Component { id: structured; ResponseFacts { dataBlock: block.modelData; textSize: view.textSize; entrance: block.part } }
                readonly property var entry: {
                    const revision = sequence.tick;
                    return sequence.entries[index];
                }
                readonly property real part: {
                    const revision = sequence.tick;
                    if (!view.animateDelivery) return 1;
                    if (!entry) return 0;
                    return entry.limit ? Math.min(1, entry.shown / entry.limit) : 1;
                }
                readonly property int cut: {
                    const revision = sequence.tick;
                    return entry?.ends?.[Math.floor(entry.shown) - 1] || 0;
                }
                readonly property real visibleExtent: {
                    if (!item || part === 0) return 0;
                    return part < 1 ? (item.revealedHeight ?? item.implicitHeight * part) : item.implicitHeight;
                }
                opacity: part === 0 ? 0 : entry?.ends ? 1 : part
                transform: [
                    Translate { y: block.modelData.type === "table" ? 6 * (1 - block.part) : 0 },
                    Scale { xScale: block.modelData.type === "chart" ? .975 + .025 * block.part : 1;
                            yScale: xScale; origin.x: block.width/2; origin.y: block.height/2 }
                ]
                Component {
                    id: textBlock
                    TypedText {
                        cursor: block.cut; fraction: block.part
                        objectName: "responseText-" + block.index
                        text: view.colorLinks(block.modelData.html || "")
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
                        readonly property real revealedHeight: quote.revealedHeight + 20
                        implicitHeight: quote.implicitHeight + 20
                        Rectangle {
                            width: 3
                            anchors.left: parent.left
                            height: parent.height
                            radius: 2
                            color: Theme.blue
                        }
                        TypedText {
                            id: quote
                            cursor: block.cut; fraction: block.part; mask: Theme.raised
                            x: 14
                            y: 10
                            width: parent.width - 26
                            color: Theme.text
                            text: view.colorLinks(block.modelData.html)
                        }
                    }
                }
                Component {
                    id: codeBlock
                    Rectangle {
                        color: Theme.bg
                        border.width: 0
                        radius: 7
                        readonly property real revealedHeight: code.revealedHeight + 55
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
                            TypedText {
                                id: code
                                cursor: block.cut; fraction: block.part; mask: Theme.bg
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
                            visible: !view.compact
                            text: "Скопировать таблицу"; glyph: "copy"; variant: "link"; typeSize: 12
                            Layout.alignment: Qt.AlignRight
                            onClicked: panel.copy(block.modelData.tsv || "")
                        }
                        Flickable {
                        Layout.fillWidth: true
                        id: table
                        property var rows: block.modelData.rows
                        FontMetrics { id: cellMeasure; font.family: view.typeface; font.pixelSize: view.textSize }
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
                                                text: view.colorLinks(parent.modelData)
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
