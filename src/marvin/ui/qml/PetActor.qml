import QtQuick

// Native atlas coordinates, including the register shared by all gestures.
// A pose is always one whole drawing. Only the path and the deck move
// between exposures. Keep the last complete drawing until the next is ready.
Item {
    id: actor
    objectName: "petSprite"
    width: 116; height: 124
    required property string resident
    required property bool moving
    required property bool reduced
    property real distance: 0
    property string phase: "rest"
    property string clip: "hold"
    property string job: ""
    property string reaction: ""
    property real t: 0
    readonly property bool walker: resident === "iva" || resident === "sol"
    readonly property real path: {
        if (phase !== "travel") return t*t*t*(10 + t*(6*t - 15))
        // Integrate a smooth velocity ramp into a steady cruise. Even a
        // short deck crossing has a coast instead of a burst at the centre.
        const ramp = .24
        const edge = Math.min(t, 1-t)
        if (edge >= ramp) return (t-ramp/2)/(1-ramp)
        const u = edge/ramp
        const p = ramp*u*u*u*(1-u/2)/(1-ramp)
        return t < .5 ? p : 1-p
    }
    readonly property real elevation: {
        if (walker) return 0
        if (phase === "rise") return 5*path
        if (phase === "travel") return 5 + .85*Math.sin(t*2*Math.PI)*Math.sin(t*Math.PI)
        return phase === "settle" ? 5*(1-path) : 0
    }

    property var pending: null
    property var cell: []
    property var sheets: []
    property int pose: -1
    property Image front: first
    readonly property bool ready: cell.length === 8 && front.status === Image.Ready
    readonly property bool failed: first.status === Image.Error || second.status === Image.Error

    function reset() {
        pending = null
        cell = []
        pose = -1
        first.page = second.page = -1
        sheets = []
    }
    function present(frame) {
        if (!sheets.length) sheets = frame.sheets
        pending = null
        const page = frame.cell[0]
        if (front.page !== page || front.status !== Image.Ready) {
            const back = front === first ? second : first
            back.page = page
            if (back.status !== Image.Ready) {
                pending = frame
                return
            }
            front = back
        }
        // Inputs can publish a new time for a drawing that is still held.
        // Leave the atlas crop intact until an actual pose change.
        if (pose !== frame.pose) cell = frame.cell
        // Both walkers face left in their atlases.
        body.mirror = walker && frame.step > 0
        pose = frame.pose
        if (!moving) return
        const spare = front === first ? second : first
        if (frame.upcoming >= 0) spare.page = frame.upcoming
        else if (page === 0 && walker && phase === "rise") spare.page = 1
        else if (page === 0 && spare.page < 0) spare.page = sheets.length - 1
        else if (page !== 0) spare.page = 0
    }

    Item {
        id: body
        objectName: "petPixels"
        visible: actor.ready
        // Calibrate the sheet row once, independent of the current bounding box.
        readonly property real sx: actor.ready ? 113 / actor.cell[7] : 1
        readonly property real sy: actor.ready ? 113 / actor.cell[6] : 1
        property bool mirror: false
        x: actor.ready ? 58 - actor.cell[5]*sx : 0
        y: 121 - height - actor.elevation
        width: actor.ready ? actor.cell[3]*sx : 0
        height: actor.ready ? actor.cell[4]*sy : 0
        clip: true
        transform: Scale { origin.x: 58 - body.x; xScale: body.mirror ? -1 : 1 }
        component Page: Image {
            property int page: -1
            source: page < 0 ? "" : "../pets/assets/" + actor.sheets[page]
            visible: actor.front === this
            asynchronous: true
            cache: false
            smooth: true
            width: implicitWidth * body.sx
            height: implicitHeight * body.sy
            x: actor.ready ? -actor.cell[1]*body.sx : 0
            y: actor.ready ? -actor.cell[2]*body.sy : 0
            onStatusChanged: {
                if (status === Image.Ready && actor.pending && actor.pending.cell[0] === page)
                    actor.present(actor.pending)
            }
        }
        Page { id: first }
        Page { id: second }
    }
}
