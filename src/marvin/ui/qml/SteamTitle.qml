import QtQuick
import QtQuick.Layouts

Txt {
    Layout.fillWidth: true
    Layout.minimumWidth: 0
    strong: true
    size: 19
    font.weight: size >= 22 ? Font.Bold : Font.DemiBold
}
