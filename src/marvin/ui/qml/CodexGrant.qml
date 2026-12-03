import QtQuick
import QtQuick.Layouts

RowLayout {
    spacing: 9
    Glyph { symbol: "codex-branch"; color: Theme.moduleStyle("codex").ink; Layout.preferredWidth: 19; Layout.preferredHeight: 19 }
    GrantRow { Layout.fillWidth: true; grantName: "codex" }
}
