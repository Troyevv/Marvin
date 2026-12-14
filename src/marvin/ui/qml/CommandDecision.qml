import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: decision
    required property var operation
    readonly property var step: operation.plan?.steps?.[0] || ({})
    readonly property var summary: operation.command_result || ({})
    readonly property bool admin: operation.plan?.elevation === true
    readonly property bool review: operation.kind === "plan"
    spacing: 12
    SectionTitle {
        Layout.fillWidth: true
        glyph: "shield-check"
        title: (decision.step.shell === "cmd" ? "CMD" : "Windows PowerShell") + " · " + (decision.step.timeout || 0) + " с"
    }
    Notice {
        Layout.fillWidth: true
        visible: decision.review
        warning: true
        message: decision.admin
                 ? "Инициатор MCP не подтверждён. После согласия Marvin запросит UAC для этой команды. Она получит права администратора и сможет изменить Windows. Вывод передаётся через MCP, текст остаётся в истории. Откат недоступен."
                 : "Инициатор MCP не подтверждён. Команда получит ваши права Windows, включая доступ к файлам и сети. Подтверждение разрешает передать вывод через MCP. Текст команды останется в истории. Откат недоступен."
    }
    Txt { Layout.fillWidth: true; strong: true; text: "Рабочая папка" }
    Txt { Layout.fillWidth: true; text: decision.step.cwd || ""; wrapMode: Text.WrapAnywhere }
    Txt { Layout.fillWidth: true; strong: true; text: decision.admin ? "Команда от имени администратора" : "Команда без повышения прав"; color: decision.admin ? Theme.amber : Theme.text }
    Card {
        Layout.fillWidth: true
        Txt {
            objectName: "commandPreview"
            Layout.fillWidth: true
            font.family: "Consolas"
            text: decision.step.command || ""
            wrapMode: Text.WrapAnywhere
        }
    }
    Card {
        Layout.fillWidth: true
        visible: decision.review && !decision.admin && !!decision.operation.plan?.verification_code
        spacing: 9
        Txt {
            Layout.fillWidth: true
            strong: true
            text: "Сверьте код с чатом · " + (decision.operation.plan?.verification_code || "")
            color: Theme.amber
        }
        Txt {
            Layout.fillWidth: true
            text: "В течение 10 минут клиент с временным ключом сможет выполнять обычные команды без новых подтверждений. Он сможет менять файлы и обращаться к сети. Код не подтверждает личность клиента."
        }
        MarvinButton {
            objectName: "approveCommandSession"
            Layout.fillWidth: true
            text: "Разрешить на 10 минут"
            enabled: !!decision.operation.digest && panel.presentedDecision === decision.operation.digest
                     && !panel.commandSession.id
            property string pressedId: ""
            property string pressedDigest: ""
            onPressed: {
                pressedId = decision.operation.plan.operation_id
                pressedDigest = decision.operation.digest
            }
            onClicked: panel.startCommandSession(pressedId, pressedDigest)
        }
    }
    Pair {
        Layout.fillWidth: true
        visible: decision.review
        label: "Подтвердить до"
        value: Theme.observationTime(new Date((decision.operation.plan?.expires || 0)*1000))
    }
    Fact {
        Layout.fillWidth: true
        visible: !decision.review
        label: "Результат"
        value: Theme.status(decision.operation.state)
        glyph: "list-checks"
    }
    Txt {
        Layout.fillWidth: true
        visible: decision.summary.exit_code != null
        text: "Код завершения " + decision.summary.exit_code
    }
    Txt {
        Layout.fillWidth: true
        visible: !!decision.operation.error
        color: Theme.amber
        text: ({"uac_cancelled":"Запрос UAC отменён. Команда не запускалась.", "nonzero_exit":"Интерпретатор вернул ошибку.", "launch_failed":"Windows не запустила команду.",
                "termination_unverified":"Завершение всех процессов не подтверждено.",
                "timeout":"Время выполнения истекло."})[decision.operation.error] || Theme.error(decision.operation.error)
    }
}
