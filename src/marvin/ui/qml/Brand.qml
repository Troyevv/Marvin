import QtQuick

Item {
    id: brand
    property string profile: Theme.profile
    implicitWidth: 130
    implicitHeight: 28
    Image {
        id: mark
        anchors.left:parent.left; anchors.verticalCenter:parent.verticalCenter
        width:parent.height; height:width
        source: panel.assetRoot + brand.profile + "-icon.svg"
        fillMode: Image.PreserveAspectFit
        sourceSize: Qt.size(Math.ceil(width * Screen.devicePixelRatio * 2), Math.ceil(height * Screen.devicePixelRatio * 2))
        mipmap: true
    }
    Image {
        anchors.left:mark.right; anchors.leftMargin:5;anchors.right:parent.right;anchors.verticalCenter:parent.verticalCenter;height:parent.height
        source: panel.assetRoot + brand.profile + "-wordmark.svg"
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio * 2)
        mipmap: true
        fillMode: Image.PreserveAspectFit
        Accessible.role: Accessible.StaticText
        Accessible.name: brand.profile.toUpperCase()
    }
}
