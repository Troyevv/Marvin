import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: quota
    required property string label
    required property var window
    readonly property var percent: Number.isFinite(window.usedPercent) ? Math.max(0, Math.min(100, 100 - window.usedPercent)) : null
    readonly property int minutes: window.windowDurationMins || 0
    readonly property string durationText: !minutes ? "" : minutes % 1440 === 0 ? minutes / 1440 + " дн." :
        minutes % 60 === 0 ? minutes / 60 + " ч" : minutes + " мин"
    readonly property color ink: percent === null ? Theme.muted : percent <= 5 ? Theme.danger : percent <= 20 ? Theme.amber : Theme.moduleStyle("codex").ink
    spacing: 5
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true; spacing: 1
            Txt { Layout.fillWidth: true; text: quota.label; strong: true }
            StatusLabel { visible: !!quota.durationText; glyph: "clock"; label: quota.durationText }
        }
        Txt { text: quota.percent == null ? "—" : "Доступно " + quota.percent + "%"; size: 21; strong: true; color: quota.ink; Accessible.name: quota.percent == null ? "Остаток неизвестен" : text }
    }
    Bar { visible: quota.percent != null; Layout.fillWidth: true; value: quota.percent ?? 0; ink: quota.ink }
    Txt {
        Layout.fillWidth: true; size: 13; color: Theme.muted
        text: quota.window.resetsAt ? "Сброс " + new Date(quota.window.resetsAt * 1000).toLocaleString(Qt.locale("ru_RU"), "d MMM yyyy, HH:mm") : "Время сброса не предоставлено"
    }
}
