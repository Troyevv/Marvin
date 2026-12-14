import QtQuick
import QtQuick.Layouts

Rectangle {
    id: hero
    required property var connection
    required property var snapshot
    required property bool moduleOn
    required property string lastState
    readonly property bool waiting: !Object.keys(snapshot).length
    readonly property bool active: !!snapshot.active
    readonly property bool available: !!snapshot.ready
    readonly property bool hasLogin: snapshot.auth === "chatgpt"
    readonly property string phase: !moduleOn ? "off" : connection.checking || active ? "active" : available ? "ready" : "blocked"
    readonly property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    readonly property color stateInk: phase === "off" || waiting ? Theme.muted : phase === "blocked" ? Theme.amber : ink
    readonly property string headline: !moduleOn ? qsTranslate("CodexHero", "Module disabled") : connection.checking ? connection.label : connection.stage === "reconnecting" ? qsTranslate("CodexHero", "Reconnecting") : waiting ? qsTranslate("CodexHero", "Checking connection") :
        active ? qsTranslate("CodexHero", "Codex is processing the request") : snapshot.reason === "codex_login" ? qsTranslate("CodexHero", "Sign-in required") :
        snapshot.reason === "codex_limits" ? qsTranslate("CodexHero", "Limit reached") :
        snapshot.reason === "codex_transport" ? qsTranslate("CodexHero", "Lost connection to Codex") :
        !available ? qsTranslate("CodexHero", "Analysis unavailable") : lastState === "succeeded" ? qsTranslate("CodexHero", "Response received") : qsTranslate("CodexHero", "Ready for requests")
    readonly property string summary: !moduleOn ? qsTranslate("CodexHero", "Enable Codex at the top of this page. Your task history is saved.") :
        connection.checking ? qsTranslate("CodexHero", "Marvin is checking the connection to OpenAI Codex.") :
        connection.stage === "reconnecting" ? qsTranslate("CodexHero", "Retry in ") + (connection.retry_in ?? 0) + qsTranslate("CodexHero", " s. ") + (snapshot.diagnostic || "") :
        active ? (snapshot.partial ? qsTranslate("CodexHero", "Read the response as it arrives.") : qsTranslate("CodexHero", "Marvin accepted the task. Waiting for a response.")) :
        snapshot.reason === "codex_limits" ? qsTranslate("CodexHero", "Check your subscription quota before the next request.") :

        !available ? snapshot.diagnostic || qsTranslate("CodexHero", "Getting App Server status…") :
        lastState === "succeeded" ? qsTranslate("CodexHero", "Open the completed response in History or continue the session via ChatGPT.") :
        qsTranslate("CodexHero", "Ask ChatGPT to send a task to Codex via Marvin.")
    implicitHeight: main.implicitHeight + 44
    radius: 12
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .35))
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Theme.warm ? "#31251c" : "#142a30" }
        GradientStop { position: 1; color: Theme.warm ? "#201b17" : "#111e29" }
    }
    ColumnLayout {
        id: main
        anchors.fill: parent; anchors.margins: 22
        spacing: 15
        RowLayout {
            Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true; spacing: 8
                RowLayout {
                    spacing: 8
                    Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: hero.stateInk }
                    Txt { text: qsTranslate("CodexHero", "OPENAI CODEX  /  ANALYSIS CHANNEL"); size: 12; font.letterSpacing: 1.15; strong: true; color: hero.ink }
                }
                Txt { Layout.fillWidth: true; text: hero.headline; size: hero.width > 620 ? 31 : 24; strong: true }
                Txt { Layout.fillWidth: true; text: hero.summary; color: Theme.muted; size: 15 }
            }
            CodexSignal {
                objectName: "codexActivity"
                visible: hero.width >= 540
                Layout.preferredWidth: Math.min(290, hero.width * .28)
                Layout.preferredHeight: hero.width > 800 ? 122 : 92
                phase: hero.phase; ink: hero.phase === "blocked" ? hero.stateInk : hero.ink
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: hero.border.color; opacity: .7 }
        GridLayout {
            Layout.fillWidth: true
            columns: hero.width >= 430 ? 3 : 1
            uniformCellWidths: true; columnSpacing: 10; rowSpacing: 8
            Repeater {
                model: [
                    {label:"App Server", value:hero.snapshot.version ? hero.snapshot.version + (hero.available ? qsTranslate("CodexHero", " · ready") : qsTranslate("CodexHero", " · detected")) : hero.moduleOn ? qsTranslate("CodexHero", "No information") : qsTranslate("CodexHero", "Off"), glyph:"codex-branch"},
                    {label:qsTranslate("CodexHero", "Authentication"), value:hero.hasLogin ? "ChatGPT" + (hero.snapshot.plan ? " · " + hero.snapshot.plan : "") : hero.snapshot.auth === "signed_out" ? qsTranslate("CodexHero", "Sign-in required") : qsTranslate("CodexHero", "No information"), glyph:"key"},
                    {label:qsTranslate("CodexHero", "Response channel"), value:hero.active ? (hero.snapshot.partial ? qsTranslate("CodexHero", "Transferring") : qsTranslate("CodexHero", "Waiting")) : qsTranslate("CodexHero", "No transfer"), glyph:"pulse"}
                ]
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 8
                    Glyph { symbol: modelData.glyph; color: hero.ink; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 3
                        Txt { Layout.fillWidth: true; text: modelData.label; color: Theme.muted; size: 12 }
                        Txt { Layout.fillWidth: true; text: modelData.value; size: 15; strong: true }
                    }
                }
            }
        }
    }
}
