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
    SectionTitle { Layout.fillWidth:true; title:"История нагрузки"; subtitle:"Пики нагрузки завершившихся и работающих процессов" }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:8
        Choice { id:period; model:["15 минут","1 час","24 часа","7 дней"]; onActivated:view.refresh() }
        Entry { id:search; maximumLength:128; placeholderText:"Название процесса"; onAccepted:view.refresh() }
        MarvinButton { glyph:"arrows-clockwise"; text:"Обновить"; onClicked:view.refresh() }
    }
    Repeater {
        model: view.allowed ? view.report.peaks || [] : []
        RowLayout {
            required property var modelData
            Layout.fillWidth:true
            Txt { Layout.fillWidth:true; text:modelData.name; strong:true }
            Txt { text:modelData.cpu == null ? "—" : modelData.cpu.toFixed(1)+" % CPU"; color:Theme.blue }
            Txt { text:(modelData.ram/1048576).toFixed(0)+" МиБ"; color:Theme.muted }
            Txt { text:new Date(modelData.observed*1000).toLocaleTimeString(Qt.locale("ru_RU"), "HH:mm"); color:Theme.muted }
        }
    }
    Txt { visible:!view.report.peaks?.length; Layout.fillWidth:true; color:Theme.muted
        text:!view.allowed ? "Для истории требуется разрешение на просмотр процессов." : view.report.error ? Theme.error(view.report.error) : "За этот период ещё нет сохранённых измерений." }
    Disclosure {
        Layout.fillWidth:true; title:"Запуск и завершение"
        Repeater {
            model:view.allowed ? view.report.events || [] : []
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.name
                value:(modelData.kind==="started"?"Запущен":"Завершён")+" · PID "+modelData.pid+" · "+new Date(modelData.observed*1000).toLocaleTimeString(Qt.locale("ru_RU"),"HH:mm:ss") }
        }
        Txt { Layout.fillWidth:true; visible:!view.report.events?.length; text:"За выбранный период переходов не зарегистрировано."; color:Theme.muted }
    }
}
