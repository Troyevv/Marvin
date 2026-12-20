import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Window {
    id: host
    required property bool editing
    property int availableHeight: 620
    property bool expanded: false
    readonly property var v: gameAssistant.view
    readonly property bool narrow: width <= 520
    readonly property bool dot: v.route === "dot"
    readonly property var target: v.windows[v.index]
    readonly property color ink: Theme.warm ? "#fff1dd" : "#edf2f8"
    readonly property color muted: Theme.warm ? "#cdb59b" : "#b0bfd0"
    readonly property color line: Theme.warm ? "#574538" : "#334459"
    readonly property color field: Theme.warm ? "#2b231e" : "#1b2633"
    readonly property color accentInk: Theme.warm ? "#301807" : "#0c2438"
    readonly property string notice: v.warning || (!target ? "Выберите доступное окно игры." :
        v.reasons[v.route] || (dot && Array.from(question.text.trim()).length > 500 ? "Dot принимает до 500 символов в вопросе." : ""))
    readonly property string status: ({
        sending: dot ? "Отправляем запрос Dot" : "Передаём кадр в Codex Sol",
        accepted: "Запрос принят Dot · ждём получения кадра", waiting: "Кадр передан · ждём ответ",
        stream: "Поступает ответ", done: "Ответ получен", cancelled: "Запрос отменён", error: "Не удалось получить ответ"
    })[v.stage] || ""
    width: 600
    height: Math.min(availableHeight, (editing ? composer.implicitHeight : answer.implicitHeight) + 24)
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | (editing ? 0 : Qt.WindowDoesNotAcceptFocus)
    color: "transparent"
    title: "Игровой ассистент"
    onVisibleChanged: if (visible) {
        expanded = false
        scroll.contentItem.contentY = 0
        if (panel.preferences.animations) reveal.restart()
    }
    function editQuestion() {
        question.text = v.draft
        question.forceActiveFocus()
        question.cursorPosition = question.length
    }
    component LabelText: Text {
        font.family: Theme.family
        font.pixelSize: 14
        color: host.ink
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        lineHeight: 1.18
    }
    component Action: Button {
        id: action
        property bool primary: false
        property bool quiet: false
        implicitHeight: 36
        implicitWidth: contentItem.implicitWidth + 22
        opacity: enabled ? 1 : .53
        font.family: Theme.family
        font.pixelSize: 14
        font.weight: primary ? Font.DemiBold : Font.Normal
        contentItem: LabelText {
            font: action.font
            text: action.text
            color: action.primary ? host.accentInk : host.ink
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            wrapMode: Text.NoWrap
        }
        background: Rectangle {
            radius: 8
            color: action.primary ? Theme.blue : action.down ? Theme.pressed : action.quiet ? "transparent" : host.field
            border.width: action.visualFocus ? 2 : 1
            border.color: action.visualFocus || action.hovered ? Theme.blue : action.primary ? "transparent" : host.line
            opacity: action.down ? .75 : 1
        }
    }
    component Dismiss: Action {
        text: "×"
        quiet: true
        font.pixelSize: 19
        implicitWidth: 34
        Accessible.name: "Скрыть"
        onClicked: gameAssistant.hide()
    }
    component Selector: Choice {
        id: pick
        implicitHeight: 36
        popup.popupType: Popup.Window
        popup.width: Math.max(width, 152)
        background: Rectangle {
            color: host.field
            radius: 8
            border.width: pick.visualFocus ? 2 : 1
            border.color: pick.hovered || pick.visualFocus ? Theme.blue : host.line
        }
    }
    Shortcut { sequence: "Escape"; enabled: host.visible && host.editing; onActivated: gameAssistant.hide() }
    Rectangle {
        id: body
        width: parent.width
        height: parent.height
        color: Theme.warm ? "#fa201710" : "#f5101923"
        radius: 10
        border.color: host.line
        Rectangle { x: 7; width: parent.width - 14; height: 2; color: Theme.blue }
        ParallelAnimation {
            id: reveal
            NumberAnimation { target: body; property: "opacity"; from: 0; to: 1; duration: 140; easing.type: Easing.OutQuad }
            NumberAnimation { target: body; property: "y"; from: -4; to: 0; duration: 140; easing.type: Easing.OutQuad }
        }
        ColumnLayout {
            id: composer
            x: 13; y: 12; width: parent.width - 26
            visible: host.editing
            spacing: 7
            RowLayout {
                Layout.fillWidth: true
                spacing: 7
                Rectangle {
                    implicitWidth: 14; implicitHeight: 12; radius: 3; color: "transparent"; border.color: Theme.blue
                    Rectangle { anchors.centerIn: parent; width: 6; height: 6; radius: 3; color: "transparent"; border.color: Theme.blue }
                }
                LabelText { visible: !host.narrow || !host.v.conversation; text: "Кадр окна"; color: host.muted; font.pixelSize: 12 }
                Selector {
                    objectName: "gameTarget"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 60
                    implicitHeight: 28
                    model: host.v.windows.map(w => w.name)
                    currentIndex: host.v.index
                    popup.width: Math.max(width, Math.min(380, host.width - 32))
                    background: Rectangle { radius: 5; color: parent.hovered ? Theme.hover : "transparent"; border.color: parent.visualFocus ? Theme.blue : "transparent" }
                    contentItem: LabelText {
                        text: host.target?.name || "Выберите окно"
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                        wrapMode: Text.NoWrap
                        elide: Text.ElideMiddle
                        rightPadding: 26
                        verticalAlignment: Text.AlignVCenter
                    }
                    onActivated: index => { gameAssistant.select(index, host.v.route); question.forceActiveFocus() }
                }
                Action {
                    visible: !!host.v.conversation
                    text: "Новый разговор"; font.pixelSize: 12; quiet: true
                    implicitHeight: 28; implicitWidth: contentItem.implicitWidth + 12
                    onClicked: { gameAssistant.reset(); question.forceActiveFocus() }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: host.line }
            GridLayout {
                columns: host.narrow ? 3 : 4
                columnSpacing: 8; rowSpacing: 6
                Layout.fillWidth: true
                TextField {
                    id: question
                    objectName: "gameQuestion"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 10
                    Layout.columnSpan: host.narrow ? 3 : 1
                    implicitHeight: 36
                    font.family: Theme.family
                    font.pixelSize: 14
                    color: host.ink
                    placeholderTextColor: host.muted
                    placeholderText: "Спросите об игре…"
                    maximumLength: 4096
                    selectByMouse: true
                    background: Rectangle { radius: 6; color: "transparent"; border.color: question.activeFocus ? Theme.blue : "transparent" }
                    onTextEdited: gameAssistant.draft(text)
                    Keys.priority: Keys.BeforeItem
                    Keys.onPressed: event => {
                        if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter) return
                        if (inputMethodComposing) return
                        event.accepted = true
                        if (!event.isAutoRepeat && send.enabled) gameAssistant.submit(text)
                    }
                }
                Selector {
                    id: routeSelector
                    objectName: "gameRoute"
                    contentItem: LabelText {
                        text: routeSelector.displayText
                        font.pixelSize: 14
                        leftPadding: 8; rightPadding: 19
                        verticalAlignment: Text.AlignVCenter
                        wrapMode: Text.NoWrap
                    }
                    Layout.preferredWidth: 121
                    Layout.minimumWidth: 95
                    Layout.fillWidth: host.narrow
                    model: ["Codex Sol", "Dot"]
                    currentIndex: host.dot ? 1 : 0
                    onActivated: index => { gameAssistant.select(host.v.index, index ? "dot" : "codex"); question.forceActiveFocus() }
                }
                Action {
                    id: send
                    objectName: "gameSend"
                    primary: true
                    text: "Отправить"
                    enabled: !host.notice && question.text.trim().length > 0 && !question.inputMethodComposing
                    onClicked: gameAssistant.submit(question.text)
                }
                Dismiss {}
            }
            GridLayout {
                columns: host.narrow ? 1 : 2
                Layout.fillWidth: true
                Layout.leftMargin: 5; Layout.rightMargin: 5
                LabelText { text: "Enter · вопрос и один кадр"; font.pixelSize: 12; color: host.muted; Layout.fillWidth: true }
                LabelText { text: "Gaming / EDGPT · по доступу"; font.pixelSize: 12; color: host.muted }
            }
            LabelText { visible: !!host.notice; Layout.fillWidth: true; text: host.notice; color: Theme.amber; font.pixelSize: 13 }
        }
        ColumnLayout {
            id: answer
            visible: !host.editing
            x: 13; y: 12; width: parent.width - 26
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                LabelText { Layout.fillWidth: true; text: host.dot ? "Dot" : "Codex Sol"; font.pixelSize: 16; font.weight: Font.DemiBold }
                Dismiss {}
            }
            LabelText {
                Layout.fillWidth: true; text: host.status; font.pixelSize: 13
                color: host.v.stage === "error" ? "#ffc0c1" : host.v.stage === "cancelled" ? Theme.amber : host.v.stage === "done" ? Theme.green : Theme.blue
            }
            ScrollView {
                id: scroll
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(content.implicitHeight, host.availableHeight - 162)
                contentWidth: availableWidth
                contentHeight: content.implicitHeight
                clip: true
                Column {
                    id: content
                    width: scroll.availableWidth - 10
                    spacing: 10
                    LabelText { width: parent.width; color: host.muted; text: host.v.question || "" }
                    LabelText { objectName: "gameResponse"; width: parent.width; text: host.v.text || "" }
                    Action {
                        visible: !!host.v.sent
                        text: host.expanded ? "▾  Данные запроса" : "▸  Данные запроса"
                        font.pixelSize: 12; quiet: true; implicitHeight: 28
                        onClicked: host.expanded = !host.expanded
                    }
                    LabelText { visible: host.expanded; width: parent.width; font.pixelSize: 12; color: host.muted; text: host.v.details || "" }
                }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: host.line }
            RowLayout {
                LabelText {
                    Layout.fillWidth: true
                    font.pixelSize: 12; color: host.muted
                    text: (host.v.sent ? "Передан кадр " + new Date(host.v.stamp).toLocaleTimeString(Qt.locale(), "HH:mm:ss") + " · " : "") + (host.target?.name || "")
                    maximumLineCount: 2; elide: Text.ElideMiddle
                }
                Action {
                    objectName: "gameFollow"
                    text: !host.v.done ? "Отменить" : host.v.stage === "done" ? "Уточнить" : "К вопросу"
                    primary: !!host.v.done
                    onClicked: host.v.done ? gameAssistant.open(true) : gameAssistant.cancel()
                }
            }
        }
    }
}
