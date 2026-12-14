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
        title: (decision.step.shell === "cmd" ? "CMD" : "Windows PowerShell") + " · " + (decision.step.timeout || 0) + qsTranslate("CommandDecision", " s")
    }
    Notice {
        Layout.fillWidth: true
        visible: decision.review
        warning: true
        message: decision.admin
                 ? qsTranslate("CommandDecision", "MCP requester unverified. After approval Marvin will request UAC elevation for this command. It will have administrator rights and can modify Windows. Output goes through MCP. The command stays in History. No rollback.")
                 : qsTranslate("CommandDecision", "MCP requester unverified. This command will run with your Windows permissions, including file and network access. Approval allows sharing output via MCP. The command stays in History. No rollback.")
    }
    Txt { Layout.fillWidth: true; strong: true; text: qsTranslate("CommandDecision", "Working folder") }
    Txt { Layout.fillWidth: true; text: decision.step.cwd || ""; wrapMode: Text.WrapAnywhere }
    Txt { Layout.fillWidth: true; strong: true; text: decision.admin ? qsTranslate("CommandDecision", "Administrator command") : qsTranslate("CommandDecision", "Standard command"); color: decision.admin ? Theme.amber : Theme.text }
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
            text: qsTranslate("CommandDecision", "Compare this code with the chat · ") + (decision.operation.plan?.verification_code || "")
            color: Theme.amber
        }
        Txt {
            Layout.fillWidth: true
            text: qsTranslate("CommandDecision", "For 10 minutes, a client with the temporary key can run standard commands without further approval, modify files and access the network. The code does not verify client identity.")
        }
        MarvinButton {
            objectName: "approveCommandSession"
            Layout.fillWidth: true
            text: qsTranslate("CommandDecision", "Allow for 10 minutes")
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
        label: qsTranslate("CommandDecision", "Approve by")
        value: Theme.observationTime(new Date((decision.operation.plan?.expires || 0)*1000))
    }
    Fact {
        Layout.fillWidth: true
        visible: !decision.review
        label: qsTranslate("CommandDecision", "Result")
        value: Theme.status(decision.operation.state)
        glyph: "list-checks"
    }
    Txt {
        Layout.fillWidth: true
        visible: decision.summary.exit_code != null
        text: qsTranslate("CommandDecision", "Exit code ") + decision.summary.exit_code
    }
    Txt {
        Layout.fillWidth: true
        visible: !!decision.operation.error
        color: Theme.amber
        text: ({"uac_cancelled":qsTranslate("CommandDecision", "UAC cancelled. The command did not run."), "nonzero_exit":qsTranslate("CommandDecision", "The interpreter returned an error."), "launch_failed":qsTranslate("CommandDecision", "Windows failed to start the command."),
                "termination_unverified":qsTranslate("CommandDecision", "Could not confirm that all processes stopped."),
                "timeout":qsTranslate("CommandDecision", "Time limit exceeded.")})[decision.operation.error] || Theme.error(decision.operation.error)
    }
}
