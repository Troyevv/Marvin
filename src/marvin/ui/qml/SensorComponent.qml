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
        Layout.fillWidth: true; glyph:"thermometer";title:"Аппаратные датчики"
        subtitle:card.componentState.version ? "Компонент Marvin · "+card.componentState.version :
            card.componentState.manage ? "Процессор и плата · для первоначальной установки потребуется UAC" :
            "Управление компонентом доступно в установленном Marvin."
    }
    Txt {
        visible: !!text; Layout.fillWidth:true; wrapMode:Text.WordWrap; color:Theme.muted
        text: card.componentState.busy ? "Windows Installer выполняет операцию…" :
            ({declined:"Установка отменена в Windows.",busy:"Windows Installer занят.",install_failed:"Windows Installer завершил операцию с ошибкой.",
            package_invalid:"Проверка пакета не прошла.",verify_failed:"Установка не подтвердилась.",reboot_required:"Windows запрашивает перезагрузку компьютера.",
            component_incompatible:"Установлена более новая версия компонента."})[card.componentState.result] || ""
    }
    Txt {
        Layout.fillWidth: true
        visible: card.componentState.driverCompatible === false || card.componentState.result === "driver_incompatible"
        color: Theme.amber
        text: "Для этого компонента требуется PawnIO 2.2.0. Проверьте установленную версию. Marvin не удаляет общий драйвер других программ."
    }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height;spacing:6
        MarvinButton { objectName:"installSensors"; visible:card.componentState.manage===true && (!card.componentState.version || card.componentState.version!==card.componentState.offered)
            enabled:!card.ticket && !card.componentState.busy && card.componentState.driverCompatible !== false;glyph:"package"
            text:card.componentState.version?"Обновить датчики и PawnIO":"Установить датчики и подписанный PawnIO"
            onClicked:card.request("install") }
        MarvinButton { objectName:"removeSensors"; visible:card.componentState.manage===true && !!card.componentState.version
            enabled:!card.ticket && !card.componentState.busy
            text:card.removing?"Подтвердить удаление":"Удалить компонент";onClicked:{if(card.removing)card.request("remove");card.removing=!card.removing} }
        MarvinButton {visible:card.removing;text:"Отмена";onClicked:card.removing=false}
    }
}
