import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "section-loadout"
    required property var ship
    readonly property color ink: Theme.warm ? Theme.blue : "#a8d7ce"
    readonly property bool narrow: width < 670
    implicitHeight: layout.implicitHeight + 40
    color: Qt.tint(Theme.bg, Qt.rgba(ink.r, ink.g, ink.b, 0.045))
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, 0.18))
    radius: 9

    function measurement(value, unit, digits) {
        return typeof value === "number" && isFinite(value)
                ? value.toLocaleString(Qt.locale("ru_RU"), "f", digits) + unit : "Нет показания"
    }
    function capacity(value, maximum) {
        if (typeof maximum !== "number") return measurement(value, " т", 1)
        if (typeof value !== "number") return "Ёмкость " + measurement(maximum, " т", 1)
        return measurement(value, "", 1) + " / " + measurement(maximum, " т", 1)
    }
    component Gauge: ColumnLayout {
        required property string label
        required property string reading
        property var percent
        property color tone: card.ink
        property string glyph: ""
        Layout.fillWidth: true
        spacing: 3
        RowLayout { Layout.fillWidth: true
            Glyph { symbol: parent.parent.glyph; visible: !!symbol; color: parent.parent.tone; implicitWidth: 15; implicitHeight: 15 }
            Txt { Layout.fillWidth: true; text: parent.parent.label; size: 12; color: Theme.muted }
        }
        Txt { Layout.fillWidth: true; text: parent.reading; size: 17; strong: true }
        Bar {
            Layout.fillWidth: true
            visible: typeof parent.percent === "number"
            value: visible ? parent.percent : 0
            ink: parent.tone
            implicitHeight: 3
        }
    }

    GridLayout {
        id: layout
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
        columns: card.narrow ? 1 : 2
        columnSpacing: 28
        rowSpacing: 14
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredWidth: 290
            Layout.preferredHeight: card.narrow ? 166 : 225
            color: Theme.bg; radius: 5; border.color: Theme.border
            Canvas {
                anchors.fill: parent
                property color stroke: card.ink
                onStrokeChanged: requestPaint()
                onPaint: {
                    const c = getContext("2d"); c.reset()
                    c.strokeStyle = stroke; c.globalAlpha = 0.11
                    c.beginPath()
                    for (let x = width / 2 % 22; x < width; x += 22) { c.moveTo(x, 0); c.lineTo(x, height) }
                    for (let y = height / 2 % 22; y < height; y += 22) { c.moveTo(0, y); c.lineTo(width, y) }
                    c.stroke()
                    c.globalAlpha = 0.32; c.beginPath()
                    c.arc(width/2, height/2, height * 0.39, 0, Math.PI * 2); c.stroke()
                }
            }
            Image {
                anchors.fill: parent
                anchors.margins: 16
                source: "ships/" + (card.ship.silhouette || "unknown") + ".svg"
                sourceSize.width: 500; sourceSize.height: 400
                fillMode: Image.PreserveAspectFit
                Accessible.role: Accessible.Graphic
                Accessible.name: card.ship.model || "Неизвестный корабль"
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 420
            spacing: 7
            Txt { Layout.fillWidth: true; text: card.ship.manufacturer || "Производитель неизвестен"; size: 13; font.letterSpacing: 1.1; color: card.ink }
            Txt { Layout.fillWidth: true; text: card.ship.model || "Неизвестная модель"; size: card.narrow ? 28 : 35; strong: true }
            RowLayout {
                Layout.fillWidth: true
                visible: !!card.ship.callsign || !!card.ship.ident
                Txt { Layout.fillWidth: true; visible: !!card.ship.callsign; text: card.ship.callsign || ""; size: 19 }
                Badge { visible: !!card.ship.ident; text: card.ship.ident || ""; ink: card.ink }
            }
            Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.border; Layout.topMargin: 3; Layout.bottomMargin: 3 }
            GridLayout {
                columns: 2; columnSpacing: 18; rowSpacing: 10
                uniformCellWidths: true; Layout.fillWidth: true
                Gauge { label: "Корпус"; glyph: "shield"; tone: card.ship.hull != null && card.ship.hull < 40 ? Theme.danger : Theme.green; reading: card.measurement(card.ship.hull, " %", 0); percent: card.ship.hull }
                Gauge { label: "Щиты"; glyph: "shield-check"; tone: card.ship.shields === "Подняты" ? Theme.green : card.ship.shields === "Опущены" ? Theme.amber : Theme.muted; reading: card.ship.shields || "Нет показания" }
                Gauge { label: "Основной бак"; glyph: "gas-pump"; reading: card.capacity(card.ship.fuel, card.ship.fuel_capacity)
                    percent: typeof card.ship.fuel === "number" && card.ship.fuel_capacity > 0 ? 100*card.ship.fuel/card.ship.fuel_capacity : null }
                Gauge { label: "Грузовой отсек"; glyph: "package"; reading: card.capacity(card.ship.cargo, card.ship.cargo_capacity)
                    percent: typeof card.ship.cargo === "number" && card.ship.cargo_capacity > 0 ? 100*card.ship.cargo/card.ship.cargo_capacity : null }
                Gauge { label: "Макс. дальность прыжка"; reading: card.measurement(card.ship.jump, " св. л.", 2) }
                Gauge { label: "Масса без груза"; reading: card.measurement(card.ship.mass, " т", 1) }
            }
        }
    }
}
