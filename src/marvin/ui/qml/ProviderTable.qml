import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

Flickable {
    id: table
    required property var columns
    required property var rows
    property bool compactRows: false
    property var weights: []
    property string emptyText: ""
    property real tableWidth: Math.max(width, columns.length * 91)
    property real totalWeight: columns.reduce((a, v, i) => a + (weights[i] || 1), 0)
    implicitHeight: body.implicitHeight + (contentWidth > width ? 9 : 0)
    contentWidth: tableWidth
    contentHeight: height
    flickableDirection: Flickable.HorizontalFlick
    clip: true
    boundsBehavior: Flickable.StopAtBounds
    ScrollBar.horizontal: MarvinScrollBar {}
    component Cells: Row {
        id: cells
        required property var values
        property bool header: false
        width: table.tableWidth
        Repeater {
            model: table.columns.length
            Item {
                id: cell
                required property int index
                readonly property var dataCell: cells.values[index] || ({})
                width: table.tableWidth * (table.weights[index] || 1) / table.totalWeight
                height: cells.header ? 45 : Math.max(51, textStack.implicitHeight + (table.compactRows ? 16 : dataCell.detail ? 39 : 25))
                ColumnLayout {
                    id: textStack
                    anchors.verticalCenter: parent.verticalCenter
                    x: 15
                    width: parent.width - 30
                    spacing: 3
                    Txt {
                        visible: !cell.dataCell.badge && !cell.dataCell.action && (cell.dataCell.percent === undefined || !!cell.dataCell.text)
                        text: typeof cell.dataCell === "string" ? cell.dataCell : (cell.dataCell.text || "")
                        size: cells.header ? 13 : 14
                        strong: !cells.header && cell.index === 0
                        color: cells.header ? Theme.muted : Theme.text
                        Layout.fillWidth: true
                    }
                    Txt {
                        visible: !!cell.dataCell.detail
                        text: cell.dataCell.detail || ""
                        size: 13
                        color: Theme.muted
                        Layout.fillWidth: true
                    }
                    Badge {
                        visible: !!cell.dataCell.badge
                        text: cell.dataCell.text || ""
                        ink: cell.dataCell.tone === "success" ? Theme.green : cell.dataCell.tone === "warning"
                                                                ? Theme.amber : Theme.muted
                    }
                    MarvinButton {
                        visible: !!cell.dataCell.action
                        text: cell.dataCell.text || ""
                        enabled: false
                        typeSize: 13
                    }
                    Bar {
                        visible: cell.dataCell.percent !== undefined
                        value: cell.dataCell.percent || 0
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }
    Column {
        id: body
        width: table.tableWidth
        Rectangle {
            width: parent.width
            height: 46
            color: "#17191e"
            Cells {
                values: table.columns
                header: true
            }
        }
        Repeater {
            model: table.rows
            Column {
                required property var modelData
                width: body.width
                Cells {
                    values: modelData
                }
                Rectangle {
                    width: parent.width
                    height: 1
                    color: Theme.border
                }
            }
        }
        Item {
            visible: !table.rows.length
            width: table.width
            height: 96
            Txt {
                anchors.centerIn: parent
                text: table.emptyText
                color: Theme.muted
                size: 14
                width: parent.width - 36
                horizontalAlignment: Text.AlignHCenter
            }
        }
    }
}
