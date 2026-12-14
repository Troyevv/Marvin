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
    SectionTitle { title:qsTranslate("FlightHotkeySetting", "In-game Command");glyph:"corners-out";subtitle:qsTranslate("FlightHotkeySetting", "Open or minimise over Elite Dangerous") }
    RowLayout {
        Layout.fillWidth:true;spacing:12
        Txt { text:qsTranslate("FlightHotkeySetting", "Current shortcut");color:Theme.muted;Layout.fillWidth:true }
        Txt {
            objectName:"flightHotkeyCurrent";text:panel.flightHotkeyActive || qsTranslate("FlightHotkeySetting", "Unavailable")
            strong:true;color:panel.flightHotkeyActive?Theme.blue:Theme.amber
        }
    }
    Flow {
        Layout.fillWidth:true;spacing:8
        MarvinButton {
            id:capture;objectName:"flightHotkeyCapture"
            text:setting.capturing?qsTranslate("FlightHotkeySetting", "Press shortcut…"):qsTranslate("FlightHotkeySetting", "Set shortcut")
            variant:setting.capturing?"primary":"normal"
            onClicked: {
                setting.candidate="";
                forceActiveFocus();
                panel.beginFlightHotkeyCapture();
            }
            onActiveFocusChanged:if(!activeFocus) panel.cancelFlightHotkeyCapture()
        }
        MarvinButton {
            objectName:"flightHotkeyReset";text:qsTranslate("FlightHotkeySetting", "Reset · Ctrl+F10")
            onClicked:setting.acceptCandidate("Ctrl+F10")
        }
    }
    Txt {
        Layout.fillWidth:true;size:13;color:Theme.muted
        text:setting.capturing?qsTranslate("FlightHotkeySetting", "Press Ctrl or Alt with another key. Esc cancels."):
             qsTranslate("FlightHotkeySetting", "Shortcut works with HUD hidden. HUD clicks pass through to the game.")
    }
    Txt {
        objectName:"flightHotkeyCandidate";Layout.fillWidth:true;visible:!!setting.candidate
        text:qsTranslate("FlightHotkeySetting", "Not assigned: ")+setting.candidate;size:13;color:Theme.amber
    }
    Txt {
        objectName:"flightHotkeyError";Layout.fillWidth:true;visible:!!panel.flightHotkeyError
        text:panel.flightHotkeyError;size:13;color:Theme.danger
    }
}
