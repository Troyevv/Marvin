pragma Singleton
import QtQuick
import QtMultimedia

QtObject {
    id: player
    property var owner
    property var output
    property Component factory: Component {
        SoundEffect {
            volume: panel.preferences.volume / 100
            muted: !panel.preferences.sound
        }
    }
    function start(item) {
        if (!panel.preferences.sound || !item.exposed || !item.allowSound) return;
        if (!output) output=factory.createObject(player);
        output.stop();
        owner=item;
        output.source=Qt.resolvedUrl("../art/"+item.profile+"-startup.wav");
        output.play();
    }
    function stop(item) {
        if (owner===item && output) { output.stop();owner=null; }
    }
}
