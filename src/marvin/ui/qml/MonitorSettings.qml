import QtQuick
import QtQuick.Layouts

Disclosure {
    id: settings
    title: "Фоновый мониторинг"
    property var choices: ({})
    property string ticket: ""
    Component.onCompleted: ticket=panel.inspectPage("system_monitor",{page:"settings"})
    Connections {
        target: panel
        function onInspectionReady(id,value) { if (id===settings.ticket && value.settings) settings.choices=value.settings }
    }
    Repeater {
        model:[["resources","Ресурсы компьютера"],["gpu","Загрузка GPU и видеопамять"],["temperatures","Температуры"],["processes","Процессы и история нагрузки"],["network","Адаптеры, соединения и трафик"],["services","Службы Windows"],["applications","Установленные приложения"],["disks","Накопители и свободное место"]]
        RowLayout {
            required property var modelData
            Layout.fillWidth:true
            Txt { Layout.fillWidth:true; text:modelData[1] }
            Switcher { label:modelData[1]; checked:settings.choices[modelData[0]]!==false && settings.choices[modelData[0]]!==0
                onClicked: settings.ticket=panel.inspectPage("system_monitor_setting",{category:modelData[0],enabled:checked}) }
        }
    }
}
