import QtQuick
import QtQuick.Layouts

Card {
    id: card
    objectName: "sensorComponent"
    property var componentState: ({})
    property string ticket: ""
    property bool removing: false
    function request(action) {
        if (!ticket) ticket=panel.inspectPage("system_sensor_component", {action:action})
    }
    Component.onCompleted: request("status")
    Connections {
        target: panel
        function onInspectionPulse() { if (card.componentState.busy) card.request("status") }
        function onInspectionReady(id, result) {
            if (id !== card.ticket) return
            card.ticket = ""
            card.componentState = result
        }
    }
    SectionTitle {
        Layout.fillWidth: true; glyph:"thermometer";title:qsTranslate("SensorComponent", "Hardware sensors")
        subtitle:card.componentState.version ? qsTranslate("SensorComponent", "Marvin component · ")+card.componentState.version :
            card.componentState.manage ? qsTranslate("SensorComponent", "CPU and motherboard · initial installation requires UAC") :
            qsTranslate("SensorComponent", "Manage components in installed Marvin.")
    }
    Txt {
        visible: !!text; Layout.fillWidth:true; wrapMode:Text.WordWrap; color:Theme.muted
        text: card.componentState.busy ? qsTranslate("SensorComponent", "Windows Installer is working…") :
            ({declined:qsTranslate("SensorComponent", "Installation cancelled in Windows."),busy:qsTranslate("SensorComponent", "Windows Installer busy."),install_failed:qsTranslate("SensorComponent", "Windows Installer failed."),
            package_invalid:qsTranslate("SensorComponent", "Package verification failed."),verify_failed:qsTranslate("SensorComponent", "Installation unconfirmed."),reboot_required:qsTranslate("SensorComponent", "Windows requests a restart."),
            component_incompatible:qsTranslate("SensorComponent", "Newer component version installed.")})[card.componentState.result] || ""
    }
    Txt {
        Layout.fillWidth: true
        visible: card.componentState.driverCompatible === false || card.componentState.result === "driver_incompatible"
        color: Theme.amber
        text: qsTranslate("SensorComponent", "This component requires PawnIO 2.2.0. Check installed version. Marvin keeps the driver shared with other apps.")
    }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height;spacing:6
        MarvinButton { objectName:"installSensors"; visible:card.componentState.manage===true && (!card.componentState.version || card.componentState.version!==card.componentState.offered)
            enabled:!card.ticket && !card.componentState.busy && card.componentState.driverCompatible !== false;glyph:"package"
            text:card.componentState.version?qsTranslate("SensorComponent", "Update sensors and PawnIO"):qsTranslate("SensorComponent", "Install sensors and signed PawnIO")
            onClicked:card.request("install") }
        MarvinButton { objectName:"removeSensors"; visible:card.componentState.manage===true && !!card.componentState.version
            enabled:!card.ticket && !card.componentState.busy
            text:card.removing?qsTranslate("SensorComponent", "Confirm deletion"):qsTranslate("SensorComponent", "Remove component");onClicked:{if(card.removing)card.request("remove");card.removing=!card.removing} }
        MarvinButton {visible:card.removing;text:qsTranslate("SensorComponent", "Cancel");onClicked:card.removing=false}
    }
}
