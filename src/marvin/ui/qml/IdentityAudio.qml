pragma Singleton
import QtQuick

QtObject {
    id: player
    property var owner
    property var output
    property var factory
    function start(item) {
        if (!panel.preferences.sound || !item.exposed || !item.allowSound) return;
        if (!output) {
            if (!factory) factory = Qt.createComponent(Qt.resolvedUrl("IdentitySound.qml"));
            if (factory.status !== Component.Ready) {
                console.warn(factory.errorString());
                return;
            }
            output = factory.createObject(player);
            if (!output) return;
        }
        output.stop();
        owner=item;
        output.source=Qt.resolvedUrl("../art/"+item.profile+"-startup.wav");
        output.play();
    }
    function stop(item) {
        if (owner===item && output) { output.stop();owner=null; }
    }
}
