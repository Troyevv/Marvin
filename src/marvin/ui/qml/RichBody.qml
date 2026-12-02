import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Flickable {
    id: view
    property string markdown: ""
    property int textSize: 16
    property var rich: ({})
    property string messageKey: ""
    readonly property var blocks: panel.responseBlocks(rich, markdown)
    onMessageKeyChanged: contentY = 0
    readonly property real naturalHeight: Math.ceil(blocksColumn.implicitHeight) + 4
    contentWidth: width
    contentHeight: naturalHeight
    boundsBehavior: Flickable.StopAtBounds
    clip: true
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
        spacing: 12
        Repeater {
            model: view.blocks.length
            Loader {
                id: block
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
                Component { id: chartBlock; ResponseChart { dataBlock: block.modelData; textSize: view.textSize } }
                Component { id: structured; ResponseFacts { dataBlock: block.modelData; textSize: view.textSize } }
                OpacityAnimator {
                    target: block; from: 0; to: 1; duration: Theme.warm ? Theme.micro : Theme.transition
                    running: !!block.item && Theme.motion(block) > 0
                }
                Component {
                    id: textBlock
                    Formatted {
                        text: block.modelData.html || ""
                        font.pixelSize: block.modelData.type === "heading" ? view.textSize + Math.max(2, 9
                                                                                                      - block.modelData.level
                                                                                                      * 2) : view.textSize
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
                        border.color: Theme.border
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
                        property real cellWidth: Math.max(132, Math.floor((width - 2) / Math.max(1, rows[0]?.length
                                                                                                 || 1)))
                        contentWidth: Math.max(width, cellWidth * (rows[0]?.length || 1))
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
                                            Layout.preferredWidth: table.cellWidth
                                            Layout.fillHeight: true
                                            implicitHeight: cell.implicitHeight + 16
                                            color: tr.index === 0 ? Theme.selected : tr.index % 2 ? Theme.bg : Theme.surface
                                            border.color: Theme.border
                                            Formatted {
                                                id: cell
                                                x: 9
                                                anchors.verticalCenter: parent.verticalCenter
                                                width: parent.width - 18
                                                font.weight: tr.index === 0 ? Font.DemiBold : Font.Normal
                                                horizontalAlignment: tr.index && /^[-+−]?[\d., %]+$/.test(parent.modelData) ? TextEdit.AlignRight : TextEdit.AlignLeft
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
    }
}
