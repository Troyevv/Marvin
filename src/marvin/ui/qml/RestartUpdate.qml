import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Popup {
    id: prompt
    required property var window
    readonly property var update: panel.state.updates || ({})
    readonly property bool handing: update.phase === "install"
    readonly property bool eligible: handing && window.visible || update.phase === "ready" && !!update.readyPrompt && window.visible && window.active &&
        !window.booting && !panel.preferences.dnd && !panel.decision.kind &&
        !window.modules.some(m => m.name === "edgpt" && m.game_running === true)
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(530, window.width - 30)
    padding: 21
    modal: handing
    focus: false
    closePolicy: Popup.NoAutoClose
    onEligibleChanged: eligible ? open() : close()
    Component.onCompleted: if (eligible) open()
    background: Rectangle { radius: 12; color: Theme.surface; border.color: Theme.highlight }
    contentItem: ColumnLayout {
        spacing: 14
        RowLayout {
            Layout.fillWidth: true
            Tile { glyph: prompt.handing ? "arrows-clockwise" : "check-circle"; ink: prompt.handing ? Theme.blue : Theme.green }
            SectionTitle { Layout.fillWidth: true; title: prompt.handing ? qsTranslate("RestartUpdate", "Handing over installation") : qsTranslate("RestartUpdate", "Update ready"); subtitle: prompt.handing ? prompt.update.target || "" : (prompt.update.current || "") + " → " + (prompt.update.target || "") }
        }
        Txt { Layout.fillWidth: true; text: prompt.handing
                ? qsTranslate("RestartUpdate", "Opening update window. If it does not appear, choose Marvin Recovery in Start.")
                : qsTranslate("RestartUpdate", "Package verified and saved. Marvin will close and restart to install it.") }
        Flow {
            Layout.fillWidth: true; spacing: 8
            visible: !prompt.handing
            MarvinButton { objectName: "acceptUpdateRestart"; text: qsTranslate("RestartUpdate", "Restart and install"); glyph: "arrows-clockwise"; variant: "primary"
                onClicked: panel.updateAction("restart", prompt.update.consent) }
            MarvinButton { objectName: "deferUpdateRestart"; text: qsTranslate("RestartUpdate", "Later"); onClicked: panel.updateAction("later", "") }
        }
    }
}
