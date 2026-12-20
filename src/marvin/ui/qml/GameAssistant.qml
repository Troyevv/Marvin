import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Window {
    id: host
    FontLoader { id: typography; source: "../art/Manrope.ttf" }
    readonly property string typeface: typography.status === FontLoader.Ready ? typography.name : Theme.family
    required property bool editing
    property int availableHeight: 620
    property bool expanded: false
    readonly property var v: editing ? gameAssistant.view : gameAssistant.answer
    readonly property bool dot: v.route === "dot"
    readonly property string name: dot ? "Dot" : "Sol"
    readonly property var target: v.windows?.[v.index]
    readonly property real unit: editing ? 1 : Math.min(panel.preferences.gameAssistantScale / 100, Math.max(.75, width / 280))
    readonly property int pad: Math.round(21 * unit)
    readonly property bool small: width < 440
    readonly property color accent: Theme.warm ? "#ffc07b" : "#b7e0ff"
    readonly property color ink: "#f6f9ff"
    readonly property color deep: Theme.warm ? "#21130f" : "#091625"
    readonly property color pane: Theme.warm ? "#382519" : "#152b43"
    readonly property real alpha: editing ? .84 : panel.preferences.gameAssistantOpacity / 100
    readonly property string notice: !editing ? "" : v.warning || (!target ? "Выберите окно игры через значок слева" :
        v.reasons[v.route] || (dot && Array.from(question.text.trim()).length > 500 ? "Dot принимает до 500 символов." : ""))
    readonly property int barHeight: small ? 58 : 68
    readonly property bool motion: panel.preferences.animations
    property real reveal: 1
    property real fade: 1
    width: editing ? 664 : 407
    height: Math.min(availableHeight, editing ? barHeight + (notice ? warning.implicitHeight+12 : 0)
                                              : Math.ceil(header.height + content.implicitHeight + 2*pad + 6*unit))
    flags: Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | (editing ? 0 : Qt.WindowDoesNotAcceptFocus)
    color: "transparent"
    title: "Игровой ассистент"
    onVisibleChanged: {
        enter.stop()
        leave.stop()
        if (!visible) return
        expanded = false
        scroll.contentItem.contentY = 0
        fade = 1
        reveal = motion ? 0 : 1
        if (motion) enter.start()
    }
    function editQuestion() {
        question.text = v.draft
        question.forceActiveFocus()
        question.cursorPosition = question.length
    }
    function dismiss() {
        if (leave.running || !visible) return
        enter.stop()
        routes.close()
        context.close()
        if (motion) leave.start()
        else finishDismiss()
    }
    function finishDismiss() {
        host.hide()
        if (editing) gameAssistant.dismissed()
    }
    NumberAnimation {
        id: enter
        target: host; property: "reveal"; to: 1; duration: host.editing ? 410 : 360
        easing.type: Easing.OutExpo
    }
    NumberAnimation {
        id: leave
        target: host; property: "fade"; to: 0; duration: host.editing ? 148 : 165
        easing.type: Easing.InCubic
        onFinished: host.finishDismiss()
    }
    Timer {
        interval: Math.max(1,panel.preferences.gameAssistantSeconds)*1000
        running: !host.editing && host.visible && !!host.v.done && !host.expanded && !hover.hovered
                 && panel.preferences.gameAssistantSeconds > 0 && !leave.running
        onTriggered: gameAssistant.hide()
    }
    component Copy: Text {
        font.family: host.typeface
        property int emphasis: 500
        font.variableAxes: ({ "wght": emphasis })
        font.pixelSize: Math.round(14 * host.unit)
        color: host.ink
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        lineHeight: 1.18
    }
    component Mark: Image {
        source: panel.assetRoot + Theme.profile + "-icon.svg"
        fillMode: Image.PreserveAspectFit
        sourceSize: Qt.size(88,88)
        mipmap: true
    }
    component Action: Button {
        id: action
        property string hint: ""
        property string symbol: ""
        implicitHeight: Math.round(30*host.unit)
        implicitWidth: implicitHeight
        Accessible.name: hint || text
        hoverEnabled: true
        ToolTip.text: hint
        ToolTip.delay: 600
        ToolTip.visible: hovered && !!hint && host.visible && !leave.running
        opacity: enabled ? 1 : .56
        scale: down ? .94 : 1
        background: Rectangle {
            radius: Math.min(13,height/2)
            color: action.hovered || action.visualFocus ? Qt.alpha(host.accent,.13) : "transparent"
            border.color: action.visualFocus ? host.accent : "transparent"
        }
        contentItem: Glyph {
            symbol: action.symbol
            color: action.hovered ? host.accent : "#cdd9e7"
        }
        padding: Math.round(6*host.unit)
    }
    component MenuSurface: Popup {
        popupType: Popup.Window
        padding: 8
        focus: true
        modal: false
        y: -height - 10
        onClosed: Qt.callLater(() => {
            if (!host.visible || !host.active || leave.running || context.visible || routes.visible) return
            // A native popup may retain keyboard focus until after its hide event.
            if (!question.activeFocus) host.requestActivate()
            question.forceActiveFocus()
        })
        background: Rectangle {
            color: Qt.tint(host.deep,Qt.alpha(host.accent,.06))
            radius: 16
            border.color: Qt.alpha(host.accent,.32)
        }
        enter: Transition {
            NumberAnimation { property: "opacity"; from: 0; to: 1; duration: host.motion ? 135 : 0 }
        }
    }
    Shortcut {
        sequence: "Escape"
        enabled: host.visible && host.editing && !question.inputMethodComposing && !context.visible && !routes.visible
        onActivated: gameAssistant.hide()
    }
    Copy {
        id: warning
        width: parent.width - 16
        x: 8
        visible: !!host.notice
        text: host.notice
        padding: 7
        horizontalAlignment: Text.AlignHCenter
        font.pixelSize: 13
        color: "#ffe0bb"
        opacity: host.reveal*host.fade
        Rectangle { z: -1; anchors.fill: parent; radius: 14; color: "#ef231c17" }
    }
    Rectangle {
        id: body
        width: host.width
        height: host.editing ? host.barHeight : host.height
        y: host.height-height + (host.editing ? 9 : -6)*(1-host.reveal)
        radius: host.editing ? (Theme.warm ? 18 : 32) : (Theme.warm ? 14 : 22)*host.unit
        x: host.editing ? 0 : -9*(1-host.reveal)
        scale: host.editing ? 1 : .955+.045*host.reveal*host.fade
        opacity: host.fade*host.reveal
        transform: Scale {
            origin.x: body.width/2; origin.y: body.height/2
            xScale: host.editing ? .14+.86*host.reveal*host.fade : 1
            yScale: host.editing ? .28+.72*host.reveal*host.fade : 1
        }
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop { position: 0; color: Qt.alpha(Qt.tint(host.pane,Qt.alpha(host.accent,.10)),host.alpha) }
            GradientStop { position: .22; color: Qt.alpha(host.pane,host.alpha) }
            GradientStop { position: .69; color: Qt.alpha(host.deep,host.alpha) }
            GradientStop { position: 1; color: Qt.alpha(host.pane,host.alpha) }
        }
        border.color: Qt.alpha(host.accent,.33)
        Rectangle {
            width: parent.width*.44; height: 1
            x: parent.width*(.08+.36*(1-host.reveal)); y: parent.height-1
            gradient: Gradient {
                orientation: Gradient.Horizontal
                GradientStop { position: 0; color: "transparent" }
                GradientStop { position: .42; color: Qt.alpha(host.accent,.74) }
                GradientStop { position: 1; color: "transparent" }
            }
        }
        // The glints only exist during the finite entrance and dismissal.
        Repeater {
            model: host.editing && (enter.running || leave.running) ? 14 : 0
            Rectangle {
                required property int index
                readonly property real t: host.reveal*host.fade
                width: Theme.warm ? 5 : 2
                height: Theme.warm ? 1 : 2
                radius: 1
                color: host.accent
                opacity: .84*Math.sin(Math.PI*t)
                x: body.width*(.5 + (index%2 ? 1 : -1)*(.18 + (index%5)*.064)*t)
                y: body.height*(.5 + Math.sin(index*13)*.38*t)
            }
        }
        RowLayout {
            id: composer
            visible: host.editing
            anchors.fill: parent
            anchors.leftMargin: host.small ? 7 : 13
            anchors.rightMargin: host.small ? 8 : 14
            spacing: host.small ? 4 : 12
            opacity: Math.max(0,host.reveal*host.fade*3-2)
            Action {
                id: identity
                objectName: "gameTarget"
                hint: (host.target?.name || "Окно игры") + " · один кадр"
                implicitWidth: host.small ? 34 : 43
                implicitHeight: implicitWidth
                padding: 4
                contentItem: Mark {
                    rotation: -32*(1-host.reveal)
                    Repeater {
                        model: 6
                        Rectangle {
                            required property int index
                            anchors.centerIn: parent
                            width: 15 + index*8; height: width; radius: width/2
                            color: host.accent; opacity: .048 - index*.006; z: -1
                        }
                    }
                }
                onClicked: context.open()
            }
            TextField {
                id: question
                objectName: "gameQuestion"
                Layout.fillWidth: true
                Layout.minimumWidth: 10
                Layout.fillHeight: true
                padding: 0
                font.family: host.typeface
                font.pixelSize: host.small ? 16 : 19
                font.variableAxes: ({ "wght": 510 })
                font.letterSpacing: -.28
                color: host.ink
                placeholderTextColor: "#d1ddea"
                placeholderText: host.v.conversation ? "Уточните ответ…" : host.width < 345 ? "Ваш вопрос…" : "Спросите об игре…"
                maximumLength: 4096
                selectByMouse: true
                background: null
                Accessible.name: "Вопрос об игре"
                onTextEdited: gameAssistant.draft(text)
                Keys.priority: Keys.BeforeItem
                Keys.onPressed: event => {
                    if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter || inputMethodComposing) return
                    event.accepted = true
                    if (!event.isAutoRepeat && send.enabled) gameAssistant.submit(text)
                }
            }
            Action {
                id: route
                objectName: "gameRoute"
                hint: "Получатель · " + host.name
                implicitWidth: host.small ? 50 : 64
                implicitHeight: 36
                contentItem: RowLayout {
                    spacing: 4
                    Copy { text: host.name; font.pixelSize: 15; emphasis: 660; color: host.accent }
                    Glyph { symbol: "caret-down"; color: host.accent; implicitWidth: 12; implicitHeight: 12 }
                }
                onClicked: routes.open()
            }
            Action {
                id: send
                objectName: "gameSend"
                hint: "Вопрос и один кадр · Enter"
                implicitWidth: host.small ? 34 : 39
                implicitHeight: 36
                enabled: !host.notice && question.text.trim().length > 0 && !question.inputMethodComposing
                background: Rectangle {
                    radius: Theme.warm ? 9 : 14
                    color: send.enabled ? (send.hovered ? "#ffffff" : host.accent) : "#15daeaff"
                    border.color: send.visualFocus ? "white" : "#44daeaff"
                    Behavior on color { ColorAnimation { duration: host.motion && host.visible ? 125 : 0 } }
                }
                padding: 8
                contentItem: Glyph {
                    symbol: "assistant-enter"
                    color: send.enabled ? host.deep : host.ink
                }
                onClicked: gameAssistant.submit(question.text)
            }
        }
        MenuSurface {
            id: routes
            x: host.width-width-46
            width: 184
            contentItem: Column {
                Repeater {
                    model: ["Codex Sol", "Dot"]
                    Action {
                        required property int index
                        required property string modelData
                        width: parent.width; height: 41
                        hint: modelData
                        contentItem: RowLayout {
                            Glyph {
                                implicitWidth: 18; implicitHeight: 18
                                symbol: index ? "assistant-dot" : "assistant-sol"
                                color: selected.visible ? host.accent : host.ink
                            }
                            Copy { Layout.fillWidth: true; text: modelData; color: selected.visible ? host.accent : host.ink }
                            Glyph { id: selected; implicitWidth: 17; implicitHeight: 17; symbol: "check"; visible: index === Number(host.dot); color: host.accent }
                        }
                        onClicked: { gameAssistant.select(host.v.index,index ? "dot" : "codex"); routes.close() }
                    }
                }
            }
        }
        MenuSurface {
            id: context
            width: Math.min(342,host.width)
            padding: 14
            contentItem: ColumnLayout {
                spacing: 10
                Copy { text: "Окно игры"; emphasis: 660 }
                Choice {
                    Layout.fillWidth: true
                    model: host.v.windows?.map(w => w.name) || []
                    currentIndex: host.v.index ?? -1
                    displayText: host.target?.name || "Выберите окно"
                    popup.popupType: Popup.Window
                    onActivated: index => { gameAssistant.select(index,host.v.route); context.close() }
                }
                Copy {
                    Layout.fillWidth: true; color: "#c5d3e2"; font.pixelSize: 13
                    text: "Enter отправит вопрос и один свежий кадр этого окна в " + host.name + "."
                }
                MarvinButton {
                    visible: !!host.v.conversation
                    text: "Новый разговор"; variant: "ghost"
                    onClicked: { gameAssistant.reset(); context.close() }
                }
            }
        }
        HoverHandler { id: hover; enabled: !host.editing }
        RowLayout {
            id: header
            visible: !host.editing
            x: host.pad; y: Math.round(14*host.unit)
            width: parent.width-2*x+6
            height: Math.round(30*host.unit)
            spacing: 4*host.unit
            Action {
                implicitWidth: height
                padding: 2
                hint: "Данные запроса"
                contentItem: Mark {}
                onClicked: host.expanded = !host.expanded
            }
            Copy {
                Layout.fillWidth: true
                text: host.name
                leftPadding: 4*host.unit
                color: host.accent; emphasis: 700
            }
            Action {
                objectName: "gameFollow"
                symbol: host.v.done ? "assistant-follow" : "x"
                hint: !host.v.done ? "Отменить запрос" :
                      (host.v.stage === "done" ? "Уточнить" : "К вопросу") + " · " + panel.preferences.gameAssistantKey
                onClicked: host.v.done ? gameAssistant.open(true) : gameAssistant.cancel()
            }
            Action {
                symbol: host.v.done ? "x" : "caret-down"
                hint: "Скрыть ответ"
                onClicked: gameAssistant.hide()
            }
        }
        ScrollView {
            id: scroll
            visible: !host.editing
            x: host.pad
            y: header.y+header.height+Math.round(9*host.unit)
            width: parent.width-2*x
            height: Math.max(1,parent.height-y-Math.round(15*host.unit))
            contentWidth: availableWidth
            contentHeight: content.implicitHeight
            clip: true
            opacity: Math.max(0,host.reveal*2-1)
            Column {
                id: content
                width: scroll.availableWidth-6
                spacing: 10
                Copy {
                    objectName: "gameResponse"
                    width: parent.width
                    text: host.v.text || ""
                    font.pixelSize: Math.round(17*host.unit)
                    font.letterSpacing: -.19
                    lineHeight: 1.28
                }
                Copy {
                    visible: !!text
                    width: parent.width; color: "#ffd397"; font.pixelSize: Math.round(13*host.unit)
                    text: host.v.contextNote || ""
                }
                Copy {
                    visible: host.expanded
                    width: parent.width; color: "#ccdaeb"; font.pixelSize: Math.round(13*host.unit)
                    text: [host.v.question,host.v.window,
                           host.v.sent && host.v.stamp ? "Кадр передан · " + new Date(host.v.stamp).toLocaleTimeString(Qt.locale(),"HH:mm:ss") : "",
                           host.v.details].filter(Boolean).join("\n")
                }
            }
        }
    }
}
