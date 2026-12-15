import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Steam.js" as S

Card {
    id: chart
    Layout.fillWidth: true
    pad: 14
    spacing: 8
    property bool overview: false
    readonly property var buckets: steam.stats?.by_bucket || []
    readonly property int peak: Math.max(60, ...buckets.map(b => b.observed_seconds))
    readonly property double start: Date.parse(steam.sessionPeriod.from)
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: overview ? "Игровая активность" : "Игровое время по дням"
        }
        SteamButton {
            visible: overview
            variant: "link"
            text: "История"
            glyph: "caret-right"
            onClicked: steam.go(3)
        }
    }
    SteamNote {
        text: "На этом ПК  ·  " + S.stamp(steam.sessionPeriod.from, "d MMM") + " — " + S.stamp(steam.sessionPeriod.to, "d MMM") + " · UTC"
    }
    Item {
        Layout.fillWidth: true
        implicitHeight: chart.overview ? 94 : 126
        Repeater {
            model: 4
            Rectangle {
                required property int index
                width: parent.width
                height: 1
                color: Theme.border
                y: index * (parent.height - 25) / 3
            }
        }
        Row {
            anchors.fill: parent
            Repeater {
                model: steam.days
                Item {
                    id: bar
                    required property int index
                    width: parent.width / steam.days
                    height: parent.height
                    readonly property double day: chart.start + index * 86400000
                    readonly property var point: chart.buckets.find(b => Date.parse(b.from) === day)
                    readonly property int value: point?.observed_seconds ?? -1
                    readonly property string dateLabel: new Date(day).toISOString().slice(8, 10) + "." + new Date(day).toISOString().slice(5, 7)
                    Accessible.name: dateLabel + " · " + (value < 0 ? "Нет наблюдений" : S.time(value))
                    activeFocusOnTab: true
                    Rectangle {
                        width: bar.value === 0 ? 5 : Math.min(52, bar.width * .64)
                        height: bar.value < 0 ? 24 : bar.value === 0 ? 5 : Math.max(3, (parent.height - 28) * bar.value / chart.peak)
                        x: (parent.width - width) / 2
                        y: parent.height - height - 25
                        radius: 3
                        color: bar.value < 0 ? Theme.raised : Theme.blue
                        border.color: bar.value < 0 ? Theme.muted : Theme.blue
                        opacity: bar.value < 0 ? .52 : 1
                        clip: true
                        Repeater {
                            model: bar.value < 0 ? 10 : 0
                            Rectangle {
                                required property int index
                                x: index * 7 - 8
                                width: 1
                                height: 36
                                rotation: 40
                                color: Theme.muted
                            }
                        }
                    }
                    Txt {
                        anchors.horizontalCenter: parent.horizontalCenter
                        anchors.bottom: parent.bottom
                        visible: bar.index % Math.max(1, Math.ceil(38 / bar.width)) === 0
                        size: 11
                        color: Theme.muted
                        text: bar.dateLabel
                    }
                    HoverHandler {
                        id: hover
                    }
                    ToolTip.visible: hover.hovered || activeFocus
                    ToolTip.text: Accessible.name
                }
            }
        }
    }
    SteamNote {
        text: "▧  Нет наблюдений     •  0 мин при наблюдении" + (steam.stats?.coverage_gaps?.length ? "     ·  Есть пропуски" : "")
    }
}
