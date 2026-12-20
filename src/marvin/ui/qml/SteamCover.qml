import QtQuick

Item {
    id: artwork
    property string fallbackGlyph: "media-games"
    property string url: ""
    property var large: []
    property var asset: ({})
    property bool hero: false
    property bool shade: hero
    readonly property var choices: hero ? large.concat([url]) : [url].concat(large)
    implicitWidth: 100
    implicitHeight: 48
    function load() {
        asset = visible ? panel.steam.artwork(choices) : {};
    }
    onChoicesChanged: Qt.callLater(load)
    onVisibleChanged: Qt.callLater(load)
    Component.onCompleted: Qt.callLater(load)
    Connections {
        target: panel.steam
        function onCoverReady(value) {
            if (artwork.visible && artwork.choices.includes(value))
                artwork.load();
        }
    }
    // Rectangle.clip is rectangular even with a radius. Clip the actual
    // artwork and its scrim together, including on Qt's software renderer.
    Canvas {
        id: painting
        anchors.fill: parent
        readonly property string digest: artwork.asset.key || ""
        onDigestChanged: if (available) display()
        property string loaded: ""
        property bool ready: false
        function display() {
            if (loaded)
                unloadImage(loaded);
            ready = false;
            loaded = digest ? "image://steam/" + digest : "";
            if (loaded)
                loadImage(loaded);
            requestPaint();
        }
        onAvailableChanged: if (available)
            display()
        onImageLoaded: requestPaint()
        readonly property color base: Theme.surface
        readonly property bool banner: artwork.shade
        onBaseChanged: requestPaint()
        onBannerChanged: requestPaint()
        onVisibleChanged: requestPaint()
        onPaint: {
            const ctx = getContext("2d");
            ctx.reset();
            const w = width, h = height;
            if (!w || !h)
                return;
            const radius = artwork.hero ? 14 : 7;
            ctx.beginPath();
            ctx.roundedRect(0, 0, w, h, radius, radius);
            ctx.clip();
            ready = !!loaded && isImageLoaded(loaded);
            ctx.fillStyle = ready || banner ? base : Theme.raised;
            ctx.fillRect(0, 0, w, h);
            if (!ready)
                return;
            const span = banner ? Math.min(w, Math.max(h * 2.14, w * .61)) : w;
            const sourceWidth = artwork.asset.width, sourceHeight = artwork.asset.height;
            if (!sourceWidth || !sourceHeight) return;
            // Small assets stay at their native resolution even on a high-DPI display.
            const scale = Math.min(1 / Screen.devicePixelRatio, Math.max(span / sourceWidth, h / sourceHeight));
            const iw = sourceWidth * scale, ih = sourceHeight * scale;
            const area = Math.min(span, iw);
            ctx.drawImage(loaded, w - (area + iw) / 2 - (banner ? 0 : (w-area)/2), (h - ih) / 2, iw, ih);
            if (banner) {
                const fade = ctx.createLinearGradient(w - area, 0, w, 0);
                fade.addColorStop(0, base);
                fade.addColorStop(.28, Qt.alpha(base, w < 700 ? .94 : .77));
                fade.addColorStop(.72, Qt.alpha(base, w < 700 ? .77 : .08));
                fade.addColorStop(1, Qt.alpha(base, w < 700 ? .62 : 0));
                ctx.fillStyle = fade;
                ctx.fillRect(0, 0, w, h);
                const foot = ctx.createLinearGradient(0, h * .45, 0, h);
                foot.addColorStop(0, Qt.alpha(Theme.bg, 0));
                foot.addColorStop(1, Qt.alpha(Theme.bg, .48));
                ctx.fillStyle = foot;
                ctx.fillRect(0, 0, w, h);
            }
        }
    }
    Glyph {
        visible: !painting.ready
        anchors.centerIn: parent
        anchors.horizontalCenterOffset: artwork.shade ? parent.width * .28 : 0
        symbol: artwork.fallbackGlyph
        width: artwork.hero ? 80 : 24
        height: width
        color: Theme.blue
        opacity: artwork.hero ? .36 : .85
    }
}
