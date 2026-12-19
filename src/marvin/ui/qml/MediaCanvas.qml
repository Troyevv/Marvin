import QtQuick

Canvas {
    anchors.fill: parent

    // The asynchronous page Loader can expose the scene graph while the
    // item is still hidden and empty. Paint requests made then can be lost.
    readonly property bool drawable: available && visible && width > 0 && height > 0
    onDrawableChanged: if (drawable) requestPaint()
}
