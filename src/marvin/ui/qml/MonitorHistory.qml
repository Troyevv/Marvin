import QtQuick
import QtQuick.Layouts

Card {
    id: view
    property string ticket: ""
    property var report: ({})
    property bool allowed: panel.grants.some(g=>g.name==="system_app_inventory" && g.enabled)
    function refresh() {
        if (allowed && visible) ticket=panel.inspectPage("system_monitor",{page:"history",period:[900,3600,86400,604800][period.currentIndex],query:search.text})
    }
    onAllowedChanged: { report=({}); Qt.callLater(refresh) }
    Component.onCompleted: Qt.callLater(refresh)
    Connections {
        target: panel
        function onInspectionReady(id, value) { if (id===view.ticket && view.allowed) view.report=value }
    }
    Timer { interval: 30000; repeat:true; running:view.visible && view.allowed && view.Window.window?.active === true; onTriggered:view.refresh() }
    SectionTitle { Layout.fillWidth:true; title:qsTranslate("MonitorHistory", "Load history"); subtitle:qsTranslate("MonitorHistory", "Peak load for past and running processes") }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:8
        Choice { id:period; model:[qsTranslate("MonitorHistory", "15 minutes"),qsTranslate("MonitorHistory", "1 hour"),qsTranslate("MonitorHistory", "24 hours"),qsTranslate("MonitorHistory", "7 days")]; onActivated:view.refresh() }
        Entry { id:search; maximumLength:128; placeholderText:qsTranslate("MonitorHistory", "Process name"); onAccepted:view.refresh() }
        MarvinButton { glyph:"arrows-clockwise"; text:qsTranslate("MonitorHistory", "Refresh"); onClicked:view.refresh() }
    }
    Repeater {
        model: view.allowed ? view.report.peaks || [] : []
        RowLayout {
            required property var modelData
            Layout.fillWidth:true
            Txt { Layout.fillWidth:true; text:modelData.name; strong:true }
            Txt { text:modelData.cpu == null ? "—" : modelData.cpu.toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 1)+" % CPU"; color:Theme.blue }
            Txt { text:(modelData.ram/1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 0)+qsTranslate("MonitorHistory", " MiB"); color:Theme.muted }
            Txt { text:new Date(modelData.observed*1000).toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"), "HH:mm"); color:Theme.muted }
        }
    }
    Txt { visible:!view.report.peaks?.length; Layout.fillWidth:true; color:Theme.muted
        text:!view.allowed ? qsTranslate("MonitorHistory", "History requires permission to view processes.") : view.report.error ? Theme.error(view.report.error) : qsTranslate("MonitorHistory", "No readings saved for this period yet.") }
    Disclosure {
        Layout.fillWidth:true; title:qsTranslate("MonitorHistory", "Start and exit")
        Repeater {
            model:view.allowed ? view.report.events || [] : []
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.name
                value:(modelData.kind==="started"?qsTranslate("MonitorHistory", "Started"):qsTranslate("MonitorHistory", "Ended"))+" · PID "+modelData.pid+" · "+new Date(modelData.observed*1000).toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"),"HH:mm:ss") }
        }
        Txt { Layout.fillWidth:true; visible:!view.report.events?.length; text:qsTranslate("MonitorHistory", "No transitions recorded in selected period."); color:Theme.muted }
    }
}
