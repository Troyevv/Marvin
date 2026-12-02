import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    property var message: ({})
    property bool pinned: false
    property bool interactive: true
    readonly property bool hovered: hover.hovered
    readonly property bool compactChrome: (panel.overlayGeometry.maxHeight || 510) < 200
    readonly property int inset: compactChrome ? 6 : 16
    readonly property int gap: compactChrome ? 2 : 8
    readonly property real chromeHeight: 2 * inset + 4 * gap + header.implicitHeight + titleLabel.implicitHeight + divider.implicitHeight + footer.implicitHeight
    readonly property real naturalHeight: Math.ceil(chromeHeight + body.naturalHeight)
    function boundedHeight(limit) {
        const minimum = Math.ceil(chromeHeight + panel.preferences.font * 1.45);
        return Math.max(minimum, panel.preferences.heightMode === "fixed" ? limit : Math.min(limit, naturalHeight));
    }
    signal pinRequested
    signal closeRequested(string reason)
    radius: 12
    color: "#1e222b"
    border.color: "#424b5f"
    component Action: MarvinButton {
        implicitHeight: card.compactChrome ? 28 : 37
    }
    HoverHandler {
        id: hover
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: card.inset
        spacing: card.gap
        RowLayout {
            id: header
            objectName: "answerHeader"
            Layout.fillWidth: true
            Glyph {
                symbol: "circuitry"
                color: Theme.blue
            }
            Txt {
                text: "marvin"
                strong: true
                size: 19
            }
            Badge {
                text: "Ответ"
            }
            Item {
                Layout.fillWidth: true
            }
            Action {
                enabled: card.interactive
                objectName: "pinAnswer"
                glyph: "push-pin"
                hint: card.pinned ? "Открепить" : "Закрепить"
                selected: card.pinned
                variant: "ghost"
                onClicked: card.pinRequested()
            }
            Action {
                enabled: card.interactive
                glyph: "x"
                hint: "Закрыть ответ"
                variant: "ghost"
                onClicked: card.closeRequested("dismissed")
            }
        }
        Txt {
            id: titleLabel
            text: card.message.title || ""
            strong: true
            size: 18
            Layout.fillWidth: true
            maximumLineCount: card.compactChrome ? 1 : 2
            elide: Text.ElideRight
        }
        RichBody {
            id: body
            objectName: "answerMarkdown"
            Layout.fillWidth: true
            Layout.minimumHeight: 0
            Layout.fillHeight: true
            textSize: panel.preferences.font
            markdown: card.message.content_markdown || ""
        }
        Rectangle {
            id: divider
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.border
        }
        RowLayout {
            id: footer
            objectName: "answerFooter"
            Layout.fillWidth: true
            Txt {
                text: card.pinned ? "Закреплено" : card.message.id ? "Сохранено в истории" : "Предпросмотр"
                size: 13
                color: Theme.muted
                Layout.fillWidth: true
            }
            Action {
                enabled: card.interactive
                objectName: "copyAnswer"
                glyph: "copy"
                hint: "Скопировать ответ"
                variant: "ghost"
                onClicked: panel.copy(card.message.content_markdown)
            }
            Action {
                enabled: card.interactive
                objectName: "openAnswerHistory"
                glyph: "arrow-square-out"
                text: "История"
                typeSize: 13
                variant: "ghost"
                onClicked: card.closeRequested("history")
            }
        }
    }
}
