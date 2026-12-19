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
    property var pose: []
    property var props: []
    property var front: first
    property int paintedFrames: 0
    property bool initialized: false
    readonly property bool ready: pose.length > 0 && !pets.unavailable
    function snap(value) { return Math.round(value * pixels) / pixels; }
    function select() {
        if (!initialized || !visible) return;
        pose = [];
        first.source = "";
        second.source = "";
        pets.select(resident, moving);
        present();
    }
    function pageUrl(page) {
        return Qt.resolvedUrl(assets + resident + "/atlas-" + String(page).padStart(2, "0") + ".png");
    }
    // Keep the displayed page pinned while Qt's image thread decodes its successor.
    function present() {
        const f = pets.frame;
        if (!initialized || !visible || !f.length || pets.unavailable) return;
        const url = pageUrl(f[0]);
        const back = front === first ? second : first;
        if (front.source.toString() !== url.toString()) {
            if (back.source.toString() !== url.toString()) back.source = url;
            if (back.status !== Image.Ready) return;
            front = back;
        }
        if (front.status !== Image.Ready) return;
        if (!pose.length) props = pets.objects;
        pose = f;
        paintedFrames++;
        if (f[11] >= 0) (front === first ? second : first).source = pageUrl(f[11]);
    }
    onResidentChanged: select()
    onMovingChanged: select()
    Component.onCompleted: { initialized = true; select(); }
    Connections {
        target: pets
        function onFrameChanged() { stage.present(); }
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
        readonly property real offset: stage.ready ? stage.snap(stage.pose[7] * stage.stride / 91 * stage.ratio) / stage.ratio : 0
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
                readonly property int stateCode: stage.ready ? stage.pose[8+index] : 0
                x: 176 + (index-1)*stage.stride + (index === 0 ? -38 : 38)
                y: 89
                visible: stateCode >= 0
                source: stage.themePath + modelData + (stateCode === 1 ? "-ready.png" : ".png")
                retainWhileLoading: true
            }
        }
        Rectangle {
            visible: stage.ready && stage.pose[8] === 1
            color: Theme.warm ? "#b28354" : "#60908d"
            x: 175-stage.stride; y: 120; width: 6; height: 1
        }
        Rectangle { x: 170+world.offset; y: 121; width: 44; height: 2; color: stage.ink }
        Rectangle { x: 177+world.offset; y: 123; width: 30; height: 1; color: stage.ink }
        Item {
            id: sprite
            objectName: "petSprite"
            clip: true
            x: stage.ready ? 96 + world.offset + stage.pose[5] : 0
            y: stage.ready ? stage.pose[6] : 0
            width: stage.ready ? stage.pose[3] : 0
            height: stage.ready ? stage.pose[4] : 0
            component Page: PixelImage {
                visible: stage.front === this
                x: stage.ready ? -stage.pose[1] : 0
                y: stage.ready ? -stage.pose[2] : 0
                onStatusChanged: {
                    if (status === Image.Ready) stage.present();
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
