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
    color: selected ? "#1c202b" : Theme.surface
    border.color: selected ? "#4b587b" : tap.hovered ? "#485166" : Theme.border
    readonly property bool percent: index < 2
    readonly property var value: h[keyName]
    implicitHeight: spark ? 177 : 139
    RowLayout {
        Layout.fillWidth: true
        spacing: 7
        Tile {
            glyph: ["cpu", "graphics-card", "memory", "database"][index]
            ink: ["#91aaff", "#b8a2e3", "#85b5aa", "#dab48b"][index]
            implicitWidth: 31
            implicitHeight: 31
        }
        Txt {
            text: ["Процессор", "Видеокарта", "Оперативная память", "Видеопамять"][index]
            size: 14
            Layout.fillWidth: true
            color: Theme.text
        }
        Txt {
            visible: percent && metricCard.width > 245
            text: h[index === 0 ? "cpuTemp" : "gpuTemp"] != null ? Theme.metric(h[index === 0 ? "cpuTemp" : "gpuTemp"])
                                                                   + " °C" : "Нет датчика"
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
                                                                        == null ? "Нет данных от провайдера" :
                                                                                  Theme.metric(value)
                                                                                  + "% памяти используется"
        size: 13
        color: Theme.muted
        Layout.fillWidth: true
        maximumLineCount: 2
        elide: Text.ElideRight
    }
    Bar {
        visible: !percent && value != null
        Layout.fillWidth: true
        value: metricCard.value || 0
        ink: index === 2 ? "#85b5aa" : "#dab48b"
    }
    Chart {
        visible: spark && value != null
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 15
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
