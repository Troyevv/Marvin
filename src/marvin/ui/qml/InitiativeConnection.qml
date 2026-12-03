import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: connection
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
    spacing: 6
    RowLayout {
        Layout.fillWidth: true; spacing: 7
        Rectangle { Layout.alignment: Qt.AlignTop; Layout.topMargin: 6; implicitWidth: 7; implicitHeight: 7; radius: 4
            color: connection.stage === "ready" ? Theme.green : connection.stage === "approve" ? Theme.amber : Theme.muted }
        Txt { Layout.fillWidth: true; size: 14; color: Theme.muted; text: connection.copyText[connection.stage] || "" }
    }
    GrantRow {
        visible: ["permission","notify"].includes(connection.stage)
        Layout.fillWidth: true; grantName: connection.stage === "notify" ? "dot_notify" : "dot_proactive"
    }
    Txt { visible: connection.stage === "approve"; Layout.fillWidth: true; text: connection.sub?.pending_url || ""; strong: true }
    Flow {
        visible: ["ask","approve","recover","manual"].includes(connection.stage)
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
