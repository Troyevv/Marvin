import QtQuick
import QtQuick.Layouts

Disclosure {
    id: settings
    title: qsTranslate("MonitorSettings", "Background monitoring")
    property var choices: ({})
    property string ticket: ""
    Component.onCompleted: ticket=panel.inspectPage("system_monitor",{page:"settings"})
    Connections {
        target: panel
        function onInspectionReady(id,value) { if (id===settings.ticket && value.settings) settings.choices=value.settings }
    }
    Repeater {
        model:[["resources",qsTranslate("MonitorSettings", "PC resources")],["gpu",qsTranslate("MonitorSettings", "GPU usage and video memory")],["temperatures",qsTranslate("MonitorSettings", "Temperatures")],["processes",qsTranslate("MonitorSettings", "Processes and load history")],["network",qsTranslate("MonitorSettings", "Adapters, connections and traffic")],["services",qsTranslate("MonitorSettings", "Windows services")],["applications",qsTranslate("MonitorSettings", "Installed apps")],["disks",qsTranslate("MonitorSettings", "Drives and free space")]]
        RowLayout {
            required property var modelData
            Layout.fillWidth:true
            Txt { Layout.fillWidth:true; text:modelData[1] }
            Switcher { label:modelData[1]; checked:settings.choices[modelData[0]]!==false && settings.choices[modelData[0]]!==0
                onClicked: settings.ticket=panel.inspectPage("system_monitor_setting",{category:modelData[0],enabled:checked}) }
        }
    }
}
