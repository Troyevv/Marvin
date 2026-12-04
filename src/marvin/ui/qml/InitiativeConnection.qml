import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: connection
    property bool compact: false
    signal openSettings()
    objectName: "initiativeConnection"
    readonly property var snapshot: panel.dot.initiative || ({})
    readonly property var sub: snapshot.subscription
    readonly property var setup: snapshot.setup_request
    readonly property var notify: panel.grants.find(g => g.name === "dot_notify")
    readonly property bool canAsk: panel.dot.subscribed === true
    readonly property bool inFlight: !!setup && ["pending","sent","running"].includes(setup.state) && setup.expires > Date.now()/1000
    readonly property string stage: {
        if (!shell.dotEnabled || !sub) return "inactive"
        if (sub.state === "permission_error") return "permission"
        if (notify?.enabled === false) return "notify"
        if (sub.pending_url) return "approve"
        if (sub.state === "approved") return "approved"
        if (sub.state === "verifying") return "verify"
        if (sub.subscribed && sub.state === "registered") return "ready"
        if (inFlight) return "waiting"
        if (setup || ["external_error","delivery_error","restore_required","expired"].includes(sub.state)) return "recover"
        return canAsk ? "ask" : "manual"
    }
    readonly property var copyText: ({
        inactive: shell.dotEnabled ? "Состояние подключения пока неизвестно" : "Инициатива Dot выключена",
        approved: "Адрес подтверждён. Ожидается регистрация Dot.",
        permission: "Чтобы Dot замечал изменения, разрешите передачу выбранных событий.",
        notify: "Чтобы предложения появлялись на экране, разрешите уведомления Dot.",
        approve: "Dot прислал адрес для инициативных событий. Подтвердите получателя.",
        verify: "Marvin проверяет подключение к получателю.",
        ready: "Доставка инициативы подключена",
        waiting: "Запрос отправлен в Dot. Здесь появится адрес для подтверждения.",
        ask: "Отправьте Dot запрос на подключение инициативы.",
        manual: "Для подключения вставьте инструкцию в Dot, где вы создаёте фоновые задачи.",
        recover: setup?.state === "answered" ? "Dot ответил. Регистрация пока не подтверждена." :
                 sub?.state === "delivery_error" || sub?.state === "external_error" ? "Получатель не ответил на проверку подключения." :
                 "Регистрация не завершена. Повторите запрос или передайте инструкцию в Dot."
    })
    readonly property int step: ["permission","notify"].includes(stage) ? 0 :
                                ["ask","manual","waiting","recover"].includes(stage) ? 1 : 2
    readonly property bool configuring: !["ready","inactive"].includes(stage)
    spacing: 6
    RowLayout {
        visible: connection.compact
        Layout.fillWidth: true
        spacing: 7
        StatusLabel {
            Layout.fillWidth: true
            glyph: connection.stage === "ready" ? "plugs-connected" : "plug"
            ink: connection.stage === "ready" ? Theme.green : ["recover","approve","verify"].includes(connection.stage) ? Theme.amber : Theme.muted
            label: ({ready:"Доставка инициативы подключена", inactive:"Доставка инициативы выключена",
                permission:"Доступ к инициативе закрыт", notify:"Уведомления отключены",
                approve:"Ожидает подтверждения", approved:"Ожидает регистрации Dot",
                verify:"Проверяется подключение", waiting:"Ожидает ответа Dot",
                recover:"Требуется подключение"})[connection.stage] || "Доставка инициативы не подключена"
        }
        MarvinButton {
            objectName: "overviewInitiativeSettings"
            glyph: "gear-six"; variant: "link"; text: connection.width >= 360 ? "Настройки" : ""
            hint: "Открыть настройки инициативы Dot"; typeSize: 13
            onClicked: connection.openSettings()
        }
    }
    StatusLabel {
        visible: !connection.compact
        Layout.fillWidth: true
        glyph: connection.stage === "ready" ? "check-circle" : connection.stage === "recover" ? "warning" : "plug"
        ink: connection.stage === "ready" ? Theme.green : connection.stage === "recover" ? Theme.amber : Theme.muted
        label: connection.configuring ? "Подключение инициативы" : connection.copyText[connection.stage]
    }
    RowLayout {
        visible: connection.configuring && !connection.compact; Layout.fillWidth: true; spacing: 5
        Repeater {
            model: ["Доступ","Запрос","Проверка"]
            ColumnLayout {
                id: milestone
                required property int index
                required property string modelData
                Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: 3
                Rectangle {
                    Layout.fillWidth: true; implicitHeight: 3; radius: 2
                    color: milestone.index === connection.step ? Theme.blue : milestone.index < connection.step ? Theme.green : Theme.border
                }
                Txt {
                    Layout.fillWidth: true; text: milestone.modelData; size: 13
                    strong: milestone.index === connection.step
                    color: strong ? Theme.text : Theme.muted
                }
            }
        }
    }
    Txt { visible: connection.configuring && !connection.compact; Layout.fillWidth: true; size: 14; text: connection.copyText[connection.stage] || "" }
    GrantRow {
        visible: !connection.compact && ["permission","notify"].includes(connection.stage)
        Layout.fillWidth: true; grantName: connection.stage === "notify" ? "dot_notify" : "dot_proactive"
    }
    ColumnLayout {
        visible: !connection.compact && connection.stage === "approve"; Layout.fillWidth: true; spacing: 2
        Txt { text: "Получатель"; size: 13; color: Theme.muted }
        Txt { Layout.fillWidth: true; text: connection.sub?.pending_url || ""; size: 14; wrapMode: Text.WrapAnywhere }
    }
    Flow {
        visible: !connection.compact && ["ask","approve","recover","manual"].includes(connection.stage)
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 5
        MarvinButton {
            objectName: "askDotToConnect"
            visible: connection.canAsk && ["ask","recover"].includes(connection.stage)
            enabled: !panel.dotSending
            glyph: "plug"; variant: "primary"; text: "Подключить через Dot"
            onClicked: panel.dotAction("connect_initiative","",{})
        }
        MarvinButton {
            objectName: "approveDotReceiver"
            visible: connection.stage === "approve"; glyph: "shield-check"; variant: "primary"; text: "Подтвердить адрес"
            onClicked: panel.dotAction("approve_initiative",connection.sub.pending_url,{})
        }
        MarvinButton {
            visible: connection.stage === "recover" && connection.setup?.state === "answered" && !!connection.setup?.id
            text: "Ответ Dot"; variant: "link"; onClicked: panel.messageDetails("dot:" + connection.setup.id)
        }
        MarvinButton {
            objectName: "copyDotSetup"
            visible: connection.stage === "manual" || connection.stage === "recover"
            glyph: "copy"; text: "Скопировать инструкцию"; variant: connection.canAsk ? "link" : "primary"
            onClicked: panel.copyInitiativeSetup()
        }
    }
}
