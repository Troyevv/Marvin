import QtQuick
import QtQuick.Layouts

Card {
    id: metricCard
    required property int index
    property bool selected: false
    property bool spark: true
    property var h: panel.hardware
    property string keyName: ["cpu", "gpu", "ram", "vram"][index]
    signal picked
    pad: 18
    spacing: 8
    color: selected ? Theme.selected : Theme.surface
    border.color: selected ? Theme.highlight : tap.hovered ? Theme.highlight : Theme.border
    readonly property bool percent: index < 2
    readonly property var value: h[keyName]
    implicitHeight: spark ? 177 : 150
    Layout.minimumHeight: implicitHeight
    RowLayout {
        Layout.fillWidth: true
        spacing: 7
        Glyph {
            symbol: ["cpu", "graphics-card", "memory", "database"][index]
            color: Theme.muted
            Layout.preferredWidth: 19
            Layout.preferredHeight: 19
        }
        Txt {
            text: ["Процессор", "Видеокарта", "Оперативная память", "Видеопамять"][index]
            size: 14
            Layout.fillWidth: true
            color: Theme.text
        }
        Txt {
            visible: percent && metricCard.width > 245 && h[index === 0 ? "cpuTemp" : "gpuTemp"] != null
            text: h[index === 0 ? "cpuTemp" : "gpuTemp"] != null ? Theme.metric(h[index === 0 ? "cpuTemp" : "gpuTemp"])
                                                                   + " °C" : "Темп. —"
            size: 12
            color: Theme.muted
        }
    }
    RowLayout {
        spacing: 6
        Txt {
            text: percent ? Theme.metric(value) : Theme.gb(h[keyName + "Used"])
            size: 35
            strong: true
        }
        Txt {
            text: value == null ? "" : percent ? "%" : "/ " + Theme.gb(h[keyName + "Total"]) + " ГБ"
            size: 15
            color: Theme.muted
        }
    }
    Txt {
        text: index === 0 ? (h.cpuName || "Нет данных") : index === 1 ? (h.gpuName || "Датчик GPU недоступен") : value
                                                                        == null ? "Измерение недоступно" :
                                                                                  Theme.metric(value)
                                                                                  + "% памяти используется"
        size: 13
        color: Theme.muted
        Layout.fillWidth: true
        maximumLineCount: 2
        elide: Text.ElideRight
    }
    Bar {
        visible: !spark && !percent && value != null
        Layout.fillWidth: true
        value: metricCard.value || 0
        ink: index === 2 ? "#85b5aa" : "#dab48b"
    }
    Chart {
        visible: spark && metricCard.value != null
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 30
        grid: false
        keys: [keyName]
    }
    HoverHandler {
        id: tap
    }
    TapHandler {
        onTapped: metricCard.picked()
    }
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: ["Процессор", "Видеокарта", "Оперативная память", "Видеопамять"][index]
    Keys.onSpacePressed: picked()
    Keys.onReturnPressed: picked()
}
