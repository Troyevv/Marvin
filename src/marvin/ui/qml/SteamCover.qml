import QtQuick
import QtQuick.Layouts

Rectangle {
    id: artwork
    property string url: ""
    property string key: ""
    property bool hero: false
    property bool shade: hero
    implicitWidth: 78
    implicitHeight: 42
    radius: hero ? 12 : 6
    color: Theme.raised
    clip: true
    function load() {
        key = visible && url ? panel.steam.cover(url) : "";
    }
    onUrlChanged: load()
    onVisibleChanged: if (visible)
        load()
    Component.onCompleted: load()
    Connections {
        target: panel.steam
        function onCoverReady(value) {
            if (value === artwork.url)
                artwork.load();
        }
    }
    Glyph {
        anchors.centerIn: parent
        anchors.horizontalCenterOffset: artwork.shade ? parent.width * .28 : 0
        symbol: "media-games"
        width: artwork.hero ? 80 : 24
        height: width
        color: Theme.blue
        opacity: artwork.hero ? .36 : .85
    }
    Image {
        anchors.fill: parent
        fillMode: Image.PreserveAspectCrop
        source: artwork.key ? "image://steam/" + artwork.key : ""
        asynchronous: true
        cache: false
    }
    Rectangle {
        anchors.fill: parent
        visible: artwork.shade
        radius: artwork.radius
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop {
                position: 0
                color: Qt.alpha(Theme.bg, .98)
            }
            GradientStop {
                position: .58
                color: Qt.alpha(Theme.bg, .8)
            }
            GradientStop {
                position: 1
                color: Qt.alpha(Theme.bg, .32)
            }
        }
    }
    Rectangle {
        anchors.fill: parent
        radius: artwork.radius
        border.color: Theme.border
        color: "transparent"
    }
}
