import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    property var message: ({})
    property bool pinned: false
    property bool interactive: true
    readonly property bool interacting: body.moving
    readonly property bool hovered: hover.hovered
    readonly property bool compactChrome: (panel.overlayGeometry.maxHeight || 510) < 200
    readonly property int inset: compactChrome ? 6 : width >= 610 ? 25 : 17
    readonly property int gap: compactChrome ? 2 : 9
    readonly property real chromeHeight: 2 * inset + 4 * gap + header.implicitHeight + titleLabel.implicitHeight + divider.implicitHeight + footer.implicitHeight
    readonly property real naturalHeight: Math.ceil(chromeHeight + body.naturalHeight)
    function boundedHeight(limit) {
        const minimum = Math.ceil(chromeHeight + panel.preferences.font * 1.45);
        return Math.max(minimum, panel.preferences.heightMode === "fixed" ? limit : Math.min(limit, naturalHeight));
    }
    signal pinRequested
    signal closeRequested(string reason)
    radius: 12
    color: Theme.surface
    border.color: Theme.border
    readonly property string life: ({"open":"Обновляется", "complete":"Обновление завершено", "error":"Ошибка", "cancelled":"Отменено", "timeout":"Обновление прервано"})[message.stream?.state] || ""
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
            Brand { implicitWidth: card.compactChrome ? 83 : 105; implicitHeight: card.compactChrome ? 20 : 25 }
            Rectangle {
                visible: !!card.life; width: 5; height: 5; radius: Theme.warm ? 0 : 3
                color: ["error","timeout"].includes(card.message.stream?.state) ? Theme.amber : Theme.blue
            }
            Txt {
                visible: !!card.life && card.width>385; text: card.life; size: 13; color: Theme.muted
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
            size: card.compactChrome ? 18 : card.width >= 610 ? panel.preferences.font+11 : panel.preferences.font+7
            font.letterSpacing: -.45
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
            rich: card.message.rich_response || ({})
            messageKey: card.message.id || ""
            markdown: card.message.content_markdown || ""
            streamDetail: card.message.stream?.detail || ""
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
                text: card.message.id ? (card.message.source || (card.pinned ? "Закреплено" : "Сохранено в истории")) : "Предпросмотр"
                maximumLineCount: 1; elide: Text.ElideRight
                size: 13
                color: Theme.muted
                Layout.fillWidth: true
            }
            Action {
                enabled: card.interactive
                objectName: "copyAnswer"
                glyph: "copy"
                hint: "Скопировать ответ"
                text: card.width>=515 ? "Копировать" : ""
                typeSize: 13
                variant: "ghost"
                onClicked: panel.copyResponse(card.message)
            }
            Action {
                enabled: card.interactive
                objectName: "openAnswerHistory"
                glyph: "arrow-square-out"
                text: card.width >= 385 ? "История" : ""
                hint: "Открыть в истории"
                typeSize: 13
                variant: "ghost"
                onClicked: card.closeRequested("history")
            }
        }
    }
}
