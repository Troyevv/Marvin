import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "."

TextArea {
    id: input
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    Layout.minimumHeight: 62
    Layout.preferredHeight: Math.max(62, contentHeight + topPadding + bottomPadding)
    textFormat: TextEdit.PlainText
    wrapMode: TextEdit.Wrap
    selectByMouse: true
    persistentSelection: true
    activeFocusOnTab: true
    Keys.priority: Keys.BeforeItem
    Keys.onTabPressed: nextItemInFocusChain(true).forceActiveFocus(Qt.TabFocusReason)
    Keys.onBacktabPressed: nextItemInFocusChain(false).forceActiveFocus(Qt.BacktabFocusReason)
    color: Theme.text
    selectionColor: Theme.highlight
    selectedTextColor: Theme.text
    font.family: Theme.family
    font.pixelSize: 15
    padding: 11
    background: Rectangle {
        radius: 7
        color: Theme.bg
        border.width: input.activeFocus ? 2 : 1
        border.color: input.activeFocus ? Theme.blue : Theme.border
    }
}
