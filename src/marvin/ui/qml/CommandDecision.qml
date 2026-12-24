import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: decision
    required property var operation
    readonly property var step: operation.plan?.steps?.[0] || ({})
    readonly property var summary: operation.command_result || ({})
    readonly property bool admin: operation.plan?.elevation === true
    readonly property bool review: operation.kind === "plan"
    readonly property string digest: operation.digest || ""
    readonly property bool viaServer: !!operation.plan?.tunnel_generation?.startsWith("server:")
    function resetDuration() {
        duration.currentIndex = operation.plan?.tunnel_generation?.startsWith("server:") ? 3 : 0
    }
    onDigestChanged: resetDuration()
    Component.onCompleted: resetDuration()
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
            text: decision.viaServer
                ? "Все клиенты Marvin Server с доступом к командам этого ПК смогут выполнять их с вашими правами Windows. Доступ к файлам и сети разрешён. Снимки экрана и повышение прав требуют отдельного согласия. Разрыв связи завершит сессию."
                : "Все приложения, чаты и пользователи этого туннеля смогут без повторного подтверждения выполнять обычные команды и получать снимки экрана в разрешённой области. Команды могут менять файлы и обращаться к сети. Используйте только личный туннель."
        }
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: "Срок доступа"; strong: true }
            CommandDuration {
                id: duration
                objectName: "commandSessionDuration"
            }
        }
        MarvinButton {
            objectName: "approveCommandSession"
            Layout.fillWidth: true
            text: "Разрешить на " + duration.currentText
            enabled: !!decision.operation.digest && panel.presentedDecision === decision.operation.digest
                     && !panel.commandSession.id
            property string pressedId: ""
            property string pressedDigest: ""
            property int pressedMinutes: 0
            onPressed: {
                pressedMinutes = duration.minutes
                pressedId = decision.operation.plan.operation_id
                pressedDigest = decision.operation.digest
            }
            onClicked: if (pressedMinutes === duration.minutes)
                panel.startCommandSession(pressedId, pressedDigest, pressedMinutes)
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
