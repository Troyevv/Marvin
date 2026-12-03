import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: quota
    required property string label
    required property var window
    readonly property var percent: typeof window.usedPercent === "number" ? window.usedPercent : null
    readonly property int minutes: window.windowDurationMins || 0
    readonly property string durationText: !minutes ? "" : minutes % 1440 === 0 ? minutes / 1440 + " дн." :
        minutes % 60 === 0 ? minutes / 60 + " ч" : minutes + " мин"
    readonly property color ink: percent >= 100 ? Theme.danger : Theme.moduleStyle("codex").ink
    spacing: 5
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: quota.label + (quota.durationText ? "  ·  " + quota.durationText : ""); strong: true; size: 15 }
        Txt { text: quota.percent == null ? "—" : quota.percent + "%"; size: 21; strong: true; color: quota.ink; Accessible.name: text + " использовано" }
    }
    Bar { visible: quota.percent != null; Layout.fillWidth: true; value: quota.percent ?? 0; ink: quota.ink }
    Txt {
        Layout.fillWidth: true; size: 13; color: Theme.muted
        text: quota.window.resetsAt ? "Сброс " + new Date(quota.window.resetsAt * 1000).toLocaleString(Qt.locale("ru_RU"), "d MMM yyyy, HH:mm") : "Время сброса не предоставлено"
    }
}
