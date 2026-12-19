import QtQuick
import "."

Item {
    id: stage
    objectName: "petSurface"
    readonly property string resident: panel.preferences.petCharacter
    readonly property bool moving: panel.preferences.animations
    readonly property real ratio: panel.preferences.petSize / 192
    readonly property string assets: "../pets/assets/"
    readonly property string themePath: assets + "scenes/" + Theme.profile + "/"
    readonly property color ink: Theme.warm ? "#332522" : "#132530"
    readonly property real pixels: Screen.devicePixelRatio * shell.zoom
    readonly property real stride: Math.min(91, Math.max(0, width / (2 * ratio) - 65))
    property var waiting
    property int position: 0
    property int stations: 13
    property var props: []
    property Page front: first
    property int paintedFrames: 0
    property bool initialized: false
    property bool ready: false
    function snap(value) { return Math.round(value * pixels) / pixels; }
    function select() {
        if (!initialized || !visible) return;
        ready = false;
        waiting = null;
        first.page = -1;
        second.page = -1;
        pets.select(resident, moving);
    }
    function pageUrl(page) {
        return Qt.resolvedUrl(assets + resident + "/atlas-" + String(page).padStart(2, "0") + ".png");
    }
    // Keep the displayed page pinned while Qt's image thread decodes its successor.
    function present(page, x, y, w, h, dx, dy, pos, state, next) {
        if (!initialized || !visible) return;
        let current = front;
        if (current.page !== page) {
            const back = front === first ? second : first;
            if (back.page !== page) back.page = page;
            if (back.status !== Image.Ready) {
                waiting = [page, x, y, w, h, dx, dy, pos, state, next];
                return;
            }
            current = back;
            front = current;
        }
        if (waiting) waiting = null;
        if (!ready) {
            props = pets.objects;
            ready = true;
        }
        // The software backend rounds clip edges in logical coordinates.
        // Include the atlas' transparent gutter so an odd trim at 0.5x
        // cannot drop the first row of the sprite on a 2x display.
        current.x = 1 - x;
        current.y = 1 - y;
        position = pos;
        stations = state;
        sprite.trimX = dx - 1;
        sprite.y = dy - 1;
        sprite.width = w + 2;
        sprite.height = h + 2;
        paintedFrames++;
        if (next >= 0) {
            const spare = current === first ? second : first;
            if (spare.page !== next) spare.page = next;
        }
    }
    onResidentChanged: select()
    onMovingChanged: select()
    Component.onCompleted: { initialized = true; select(); }
    Connections {
        target: pets
        function onFrameChanged(page, x, y, w, h, dx, dy, pos, state, next) {
            stage.present(page, x, y, w, h, dx, dy, pos, state, next);
        }
        function onStatusChanged() {
            if (pets.unavailable) {
                stage.waiting = null;
                stage.ready = false;
            }
        }
    }
    component PixelImage: Image {
        asynchronous: true
        cache: false
        smooth: false
        mipmap: false
    }
    PixelImage {
        objectName: "petFallback"
        visible: !stage.ready
        source: visible ? stage.assets + stage.resident + "/portrait.png" : ""
        height: 114 * stage.ratio
        width: 90 * stage.ratio
        fillMode: Image.PreserveAspectFit
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 7 * stage.ratio
    }
    Item {
        id: world
        visible: stage.ready
        width: 384; height: 128
        x: stage.snap((stage.width - width * stage.ratio) / 2)
        y: stage.snap(stage.height - height * stage.ratio)
        scale: stage.ratio
        transformOrigin: Item.TopLeft
        readonly property real offset: stage.ready ? stage.snap(stage.position * stage.stride / 91 * stage.ratio) / stage.ratio : 0
        PixelImage {
            source: stage.themePath + "terrain.png"
            width: parent.width; height: parent.height
            transform: Scale { origin.x: 192; xScale: (stage.stride+38)/129 }
        }
        Repeater {
            model: stage.props
            PixelImage {
                required property string modelData
                required property int index
                readonly property int stateCode: Math.floor(stage.stations / Math.pow(3, index)) % 3 - 1
                x: 176 + (index-1)*stage.stride + (index === 0 ? -38 : 38)
                y: 89
                visible: stateCode >= 0
                source: stage.themePath + modelData + (stateCode === 1 ? "-ready.png" : ".png")
                retainWhileLoading: true
            }
        }
        Rectangle {
            visible: stage.ready && stage.stations % 3 === 2
            color: Theme.warm ? "#b28354" : "#60908d"
            x: 175-stage.stride; y: 120; width: 6; height: 1
        }
        Rectangle { x: 170+world.offset; y: 121; width: 44; height: 2; color: stage.ink }
        Rectangle { x: 177+world.offset; y: 123; width: 30; height: 1; color: stage.ink }
        Item {
            id: sprite
            objectName: "petSprite"
            clip: true
            property int trimX: 0
            x: 96 + world.offset + trimX
            component Page: PixelImage {
                property int page: -1
                source: page < 0 ? "" : stage.pageUrl(page)
                visible: stage.front === this
                onStatusChanged: {
                    if (status === Image.Ready && stage.waiting && stage.waiting[0] === page)
                        stage.present(...stage.waiting);
                    if (status === Image.Error && stage.visible) pets.resourceError();
                }
            }
            Page { id: first }
            Page { id: second }
        }
        Item {
            x: 156+world.offset; y: 4; width: 72; height: 122
            enabled: stage.moving && stage.ready
            HoverHandler {
                onHoveredChanged: if (hovered) pets.interact("notice", point.position.x < 36)
            }
            TapHandler { onTapped: pets.interact("tap", false) }
        }
    }
}
