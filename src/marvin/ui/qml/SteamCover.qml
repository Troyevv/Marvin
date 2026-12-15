import QtQuick

Item {
    id: artwork
    property string url: ""
    property string key: ""
    property bool hero: false
    property bool shade: hero
    implicitWidth: 100
    implicitHeight: 48
    function load() {
        key = visible && url ? panel.steam.cover(url) : "";
    }
    onKeyChanged: if (painting.available)
        painting.display()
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
    // Rectangle.clip is rectangular even with a radius. Clip the actual
    // artwork and its scrim together, including on Qt's software renderer.
    Canvas {
        id: painting
        anchors.fill: parent
        property string loaded: ""
        property bool ready: false
        function display() {
            if (loaded)
                unloadImage(loaded);
            ready = false;
            loaded = artwork.key ? "image://steam/" + artwork.key : "";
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
            // Steam Store header artwork uses the 460 × 215 aspect ratio.
            const iw = Math.max(span, h * 460 / 215), ih = iw * 215 / 460;
            ctx.drawImage(loaded, w - (span + iw) / 2, (h - ih) / 2, iw, ih);
            if (banner) {
                const fade = ctx.createLinearGradient(w - span, 0, w, 0);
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
        symbol: "media-games"
        width: artwork.hero ? 80 : 24
        height: width
        color: Theme.blue
        opacity: artwork.hero ? .36 : .85
    }
}
