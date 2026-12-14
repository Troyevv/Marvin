import QtQuick
import "."

Text {
    property real px: 24
    property bool strong: false
    color: Theme.warm ? "#fff0db" : "#f6f7fa"
    font.family: Theme.family
    font.weight: strong ? Font.Bold : Font.Normal
    font.pixelSize: Math.round(px)
    textFormat: Text.PlainText
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
    renderType: Text.QtRendering
}
