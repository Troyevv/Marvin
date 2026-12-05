import QtQuick
import QtQuick.Window
import QtQuick.Layouts

Card {
    id:setting
    pad:14
    property string candidate:""
    readonly property bool capturing:panel.flightHotkeyCapturing
    function acceptCandidate(value) {
        if(!value) return;
        candidate=value;
        if(panel.setFlightHotkey(value)) candidate="";
    }
    onVisibleChanged:if(!visible) panel.cancelFlightHotkeyCapture()
    Component.onDestruction:panel.cancelFlightHotkeyCapture()
    Connections {
        target:panel
        function onFlightHotkeyCaptured(value) { setting.acceptCandidate(value); }
    }
    Connections {
        target:setting.Window.window
        function onActiveChanged() {
            if(!setting.Window.window.active) panel.cancelFlightHotkeyCapture();
        }
    }
    SectionTitle { title:"Игровой Command";glyph:"corners-out";subtitle:"Открыть или свернуть поверх Elite Dangerous" }
    RowLayout {
        Layout.fillWidth:true;spacing:12
        Txt { text:"Действующее сочетание";color:Theme.muted;Layout.fillWidth:true }
        Txt {
            objectName:"flightHotkeyCurrent";text:panel.flightHotkeyActive || "Недоступно"
            strong:true;color:panel.flightHotkeyActive?Theme.blue:Theme.amber
        }
    }
    Flow {
        Layout.fillWidth:true;spacing:8
        MarvinButton {
            id:capture;objectName:"flightHotkeyCapture"
            text:setting.capturing?"Нажмите сочетание…":"Назначить сочетание"
            variant:setting.capturing?"primary":"normal"
            onClicked: {
                setting.candidate="";
                forceActiveFocus();
                panel.beginFlightHotkeyCapture();
            }
            onActiveFocusChanged:if(!activeFocus) panel.cancelFlightHotkeyCapture()
        }
        MarvinButton {
            objectName:"flightHotkeyReset";text:"Сбросить · Ctrl+F10"
            onClicked:setting.acceptCandidate("Ctrl+F10")
        }
    }
    Txt {
        Layout.fillWidth:true;size:13;color:Theme.muted
        text:setting.capturing?"Нажмите Ctrl или Alt вместе с клавишей. Esc — отмена.":
             "Сочетание применяется сразу. HUD показывает действующее сочетание; щелчки проходят в игру."
    }
    Txt {
        objectName:"flightHotkeyCandidate";Layout.fillWidth:true;visible:!!setting.candidate
        text:"Не назначено: "+setting.candidate;size:13;color:Theme.amber
    }
    Txt {
        objectName:"flightHotkeyError";Layout.fillWidth:true;visible:!!panel.flightHotkeyError
        text:panel.flightHotkeyError;size:13;color:Theme.danger
    }
}
