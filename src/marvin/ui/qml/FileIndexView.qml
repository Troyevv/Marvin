import QtQuick
import QtQuick.Layouts

Card {
    id: view
    objectName: "fileIndexAnalytics"
    required property string selection
    property string ticket: ""
    property var result: ({})
    property int range: 24
    readonly property bool paused: !!result.paused
    readonly property string phase: ({waiting:"Ожидание построения", building:"Первичная индексация",
        checking:"Актуализация", reconciling:"Сверка файловой системы", ready:"Индекс доступен",
        pause:"На паузе", cancel:"Построение отменено", unavailable:"Источник недоступен"})[result.state] || "Чтение индекса"
    function bytes(n) {
        if(typeof n!=="number") return "Нет данных"
        let unit=0, size=n
        while(Math.abs(size)>=1024 && unit<4){ size/=1024; ++unit }
        return size.toLocaleString(Qt.locale("ru_RU"),"f",unit?1:0)+" "+["Б","КиБ","МиБ","ГиБ","ТиБ"][unit]
    }
    function fetch(action) {
        if (selection) ticket=panel.inspectPage("file_index",{scope_id:selection,action:action,hours:range})
    }
    onSelectionChanged:{ ticket=""; result=({}); Qt.callLater(fetch,"read") }
    Component.onCompleted: Qt.callLater(fetch,"read")
    Connections { target:panel; function onInspectionReady(id,data){ if(id===view.ticket){ view.ticket="";view.result=data } } }
    Timer { interval:view.result.state==="ready"?5000:1200; repeat:true;running:view.visible && view.Window.window?.visible === true
        onTriggered:if(!view.ticket)view.fetch("read") }
    spacing:12
    RowLayout {
        Layout.fillWidth:true
        Tile { glyph:"database"; ink:Theme.blue }
        SectionTitle { Layout.fillWidth:true; title:"Файловый индекс"
            subtitle:view.result.updated?"Последняя сверка · "+Theme.observationTime(new Date(view.result.updated*1000)):"Доступны проверенные записи выбранной области" }
        Badge { text:view.phase; ink:view.result.state==="ready"?Theme.green:Theme.amber }
    }
    Txt { Layout.fillWidth:true; color:Theme.muted
        text: (view.result.mechanism==="usn"?"NTFS · журнал изменений":view.result.mechanism==="directory_changes"?"Уведомления Windows · сверка после перезапуска":"Периодическая сверка каталогов") +
              (view.result.processed != null?"   ·   Обработано записей: "+view.result.processed:"") }
    Notice { visible:!!view.result.error || !!view.result.skipped; Layout.fillWidth:true; warning:true
        message:view.result.error ? ({"file_index_unreadable":"Не удалось открыть базу индекса. Данные профиля сохранены.","storage_limit":"Достигнут предел размера индекса.","access_or_volume_unavailable":"Диск отключён, изменился или доступ к области закрыт."})[view.result.error] || Theme.error(view.result.error)
            : "Пропущено недоступных каталогов: "+(view.result.skipped || 0) }
    Txt { Layout.fillWidth:true; visible:!!view.result.rebuilt_after_damage; color:Theme.amber
        text:"Повреждённая копия индекса сохранена. System восстанавливает данные из разрешённых каталогов." }
    Txt { Layout.fillWidth:true; size:13; color:Theme.muted
        text:"Размеры относятся к выбранной области. Защищённые каталоги и точки повторной обработки исключены." }
    Flow { Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:8
        MarvinButton { text:view.paused?"Продолжить":"Пауза"; enabled:!view.ticket; onClicked:view.fetch(view.paused?"resume":"pause") }
        MarvinButton { text:"Сверить"; glyph:"arrows-clockwise"; enabled:!view.ticket; onClicked:view.fetch("reconcile") }
        MarvinButton { visible:["building","reconciling"].includes(view.result.state); text:"Отменить"; onClicked:view.fetch("cancel") }
    }
    GridLayout {
        Layout.fillWidth:true; columns:width<580?1:2; uniformCellWidths:true; columnSpacing:24; rowSpacing:14
        ColumnLayout {
            Layout.fillWidth:true; Layout.alignment:Qt.AlignTop
            Txt { text:"По категориям"; strong:true; size:17 }
            Repeater {
                model:view.result.categories || []
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth:true
                    Pair { Layout.fillWidth:true; label:modelData.category; value:view.bytes(modelData.bytes) }
                    Bar { Layout.fillWidth:true; value:100*modelData.bytes/Math.max(1,view.result.categories[0].bytes); ink:Theme.blue }
                }
            }
            Txt {visible:!!view.result.physical;Layout.fillWidth:true;color:Theme.muted; text:"Выделено на диске: "+view.bytes(view.result.physical?.bytes) +
                (view.result.physical?.unknown?" · без измерения для "+view.result.physical.unknown+" файлов":"") }
        }
        ColumnLayout {
            Layout.fillWidth:true; Layout.alignment:Qt.AlignTop
            Txt { text:"Крупнейшие каталоги"; strong:true; size:17 }
            Repeater { model:(view.result.folders || []).slice(0,6)
                Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:view.bytes(modelData.bytes) } }
            Txt { text:"Крупнейшие файлы"; strong:true; size:17; Layout.topMargin:8 }
            Repeater { model:(view.result.files || []).slice(0,6)
                Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:view.bytes(modelData.bytes) } }
        }
    }
    Disclosure {
        Layout.fillWidth: true; title: "Временные файлы"
        id: temporary
        readonly property var summary: (view.result.categories || []).find(c => c.category === "Временные файлы")
        Txt { Layout.fillWidth:true; color:Theme.muted
            text: temporary.summary ? temporary.summary.count+" файлов · "+view.bytes(temporary.summary.bytes) : "В доступной части индекса подходящих файлов пока нет" }
        Repeater { model: view.result.temporary_files || []
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:view.bytes(modelData.bytes) } }
        Txt { Layout.fillWidth:true; color:Theme.muted; size:13
            text: "Учитываются поддерживаемые временные файлы и дампы старше семи суток. Очистка требует отдельного плана." }
    }
    Disclosure {
        Layout.fillWidth:true; title:"Динамика занятого места"
        Choice { model:["24 часа","7 дней","30 дней"]; onActivated:index=>{view.range=[24,168,720][index];view.fetch("read")} }
        Repeater { model:(view.result.growth || []).slice(0,6)
            Pair { required property var modelData; Layout.fillWidth:true; label:modelData.path; value:"+"+view.bytes(modelData.bytes) } }
        Txt { Layout.fillWidth:true; color:Theme.muted; text: {
            const h=view.result.history || []
            const last=view.result.latest
            if(!h.length || !last) return "Для сравнения нужны наблюдения индекса."
            return "Свободное место на томе: "+view.bytes(last.free-h[0].free)+"   ·   Логический объём области: "+view.bytes(last.used-h[0].used)
        }}
        Txt { Layout.fillWidth:true; size:13; color:Theme.muted; text: {
            const growth=view.result.growth || []
            if(!growth.length) return "Рост каталогов за выбранный период не зарегистрирован."
            return "Наибольший наблюдаемый прирост: "+growth[0].path+" (+"+view.bytes(growth[0].bytes)+"). Вложенные каталоги входят в размер родителей."
        }}
    }
}
