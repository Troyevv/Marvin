pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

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
    readonly property var categories: result.categories || []
    // All three metrics come from the same authorized read transaction.
    readonly property bool measured: result.directory_count != null
    readonly property real logicalBytes: categories.reduce((sum, item) => sum + item.bytes, 0)
    readonly property real fileCount: categories.reduce((sum, item) => sum + item.count, 0)
    readonly property bool complete: result.state === "ready" && !result.skipped
    readonly property bool working: ["building","checking","reconciling"].includes(result.state)
    readonly property var categoryPalette: ({
        "Изображения": ["camera", Theme.moduleStyles.desktop.ink],
        "Видео": ["play", Theme.moduleStyles.system.ink],
        "Аудио": ["pulse", Theme.green],
        "Архивы": ["archive", Theme.amber],
        "Документы": ["file-text", Theme.blue],
        "Временные файлы": ["timer", Theme.danger],
        "Приложения": ["package", "#80d5c5"],
        "Прочее": ["stack", Theme.muted]
    })
    function categoryStyle(name) { return categoryPalette[name] || categoryPalette["Прочее"] }
    function number(value) { return value.toLocaleString(Qt.locale("ru_RU"), "f", 0) }
    spacing: 14

    GridLayout {
        Layout.fillWidth: true
        columns: width < 360 ? 1 : 2
        SectionTitle { Layout.fillWidth: true; title: "Файловый индекс"; glyph: "database"; titleSize: 21 }
        Badge { text: view.phase; ink: view.result.error ? Theme.danger : view.complete ? Theme.green : Theme.amber }
    }
    RowLayout {
        Layout.fillWidth: true; spacing: 6
        Glyph { symbol: "clock"; color: Theme.muted; Layout.preferredWidth: 15; Layout.preferredHeight: 15 }
        Txt { Layout.fillWidth: true; size: 13; color: Theme.muted
            text: view.result.updated ? "Последняя сверка · " + Theme.observationTime(new Date(view.result.updated*1000))
                                      : "Полная сверка ещё не завершена" }
    }
    RowLayout {
        visible: view.measured && !view.complete
        Layout.fillWidth: true
        BusyIndicator { running: view.working && visible && view.Window.window?.visible === true
            visible: view.working; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
        Txt { Layout.fillWidth: true; color: Theme.amber; size: 14
            text: "Данные неполные" + (view.working && view.result.processed != null ? " · обработано записей: " + view.number(view.result.processed) : "") }
    }
    GridLayout {
        Layout.fillWidth: true; columns: width < 505 ? 1 : 3
        columnSpacing: 8; rowSpacing: 6; uniformCellWidths: true
        SummaryCard { objectName: "indexAreaSize"; Layout.fillWidth: true; Layout.fillHeight: true
            glyph: "hard-drives"; ink: Theme.blue; title: "Размер области"
            value: view.measured ? view.bytes(view.logicalBytes) : "—" }
        SummaryCard { objectName: "indexFiles"; Layout.fillWidth: true; Layout.fillHeight: true
            glyph: "file-text"; ink: Theme.green; title: "Файлов"
            value: view.measured ? view.number(view.fileCount) : "—" }
        SummaryCard { objectName: "indexFolders"; Layout.fillWidth: true; Layout.fillHeight: true
            glyph: "folder"; ink: Theme.amber; title: "Каталогов"
            value: view.measured ? view.number(view.result.directory_count) : "—" }
    }

    SectionTitle { Layout.fillWidth: true; title: "По категориям"; glyph: "squares-four" }
    Row {
        id: segments
        visible: view.logicalBytes > 0
        Layout.fillWidth: true; Layout.preferredHeight: 10
        Repeater {
            model: view.categories
            Rectangle {
                required property var modelData
                width: segments.width * modelData.bytes / Math.max(1, view.logicalBytes)
                height: 10; color: view.categoryStyle(modelData.category)[1]
            }
        }
    }
    GridLayout {
        Layout.fillWidth: true; columns: width < 520 ? 1 : width < 900 ? 2 : 3
        columnSpacing: 22; rowSpacing: 7; uniformCellWidths: true
        Repeater {
            model: view.categories
            RowLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 7
                Glyph { symbol: view.categoryStyle(modelData.category)[0]; color: view.categoryStyle(modelData.category)[1]
                    Layout.preferredWidth: 18; Layout.preferredHeight: 18 }
                Txt { Layout.fillWidth: true; text: modelData.category; size: 14 }
                Txt { text: view.bytes(modelData.bytes); strong: true; size: 14 }
            }
        }
    }
    Txt { visible: view.measured && !view.categories.length; Layout.fillWidth: true
        color: Theme.muted; text: "В доступной части области файлов пока нет." }

    component Ranking: ColumnLayout {
        id: ranking
        required property string heading
        required property string symbol
        required property color accent
        required property var entries
        Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 9
        SectionTitle { Layout.fillWidth: true; title: ranking.heading; glyph: ranking.symbol; ink: ranking.accent; titleSize: 17 }
        Repeater {
            model: ranking.entries.slice(0,6)
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 3
                RowLayout {
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 1
                        text: modelData.path; size: 14; maximumLineCount: 1; wrapMode: Text.NoWrap; elide: Text.ElideMiddle
                        HoverHandler { id: hover }
                        ToolTip.visible: hover.hovered && truncated; ToolTip.text: text; ToolTip.delay: 450 }
                    Txt { text: view.bytes(modelData.bytes); size: 13; strong: true }
                }
                Bar { Layout.fillWidth: true; implicitHeight: 3; ink: ranking.accent
                    value: 100 * modelData.bytes / Math.max(1, ranking.entries[0].bytes) }
            }
        }
        Txt { visible: !ranking.entries.length; text: "Нет данных для сравнения"; size: 13; color: Theme.muted }
    }
    GridLayout {
        Layout.fillWidth: true; columns: width < 600 ? 1 : 2
        uniformCellWidths: true; columnSpacing: 24; rowSpacing: 12
        Ranking { heading: "Крупнейшие каталоги"; symbol: "folder-open"; accent: Theme.amber; entries: view.result.folders || [] }
        Ranking { heading: "Крупнейшие файлы"; symbol: "file-text"; accent: Theme.blue; entries: view.result.files || [] }
    }
    Notice { visible: !!view.result.error || !!view.result.skipped; Layout.fillWidth: true; warning: true
        message: view.result.error ? ({"file_index_unreadable":"Не удалось открыть базу индекса. Данные профиля сохранены.","storage_limit":"Достигнут предел размера индекса.","access_or_volume_unavailable":"Диск отключён, изменился или доступ к области закрыт."})[view.result.error] || Theme.error(view.result.error)
            : "Пропущено недоступных каталогов: " + (view.result.skipped || 0) }
    Txt { Layout.fillWidth: true; visible: !!view.result.rebuilt_after_damage; color: Theme.amber
        text: "Повреждённая копия сохранена. System восстанавливает индекс." }
    Flow {
        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 7
        MarvinButton { text: "Сверить индекс"; glyph: "arrows-clockwise"; enabled: !view.ticket; onClicked: view.fetch("reconcile")
            hint: "Проверить изменения в выбранной области" }
        MarvinButton { text: view.paused ? "Продолжить" : "Пауза"; enabled: !view.ticket; onClicked: view.fetch(view.paused ? "resume" : "pause") }
        MarvinButton { visible: ["building","reconciling"].includes(view.result.state); text: "Отменить"; onClicked: view.fetch("cancel") }
    }
    Disclosure {
        Layout.fillWidth: true; title: "Сведения об индексе"
        Txt { Layout.fillWidth: true; color: Theme.muted
            text: ({"usn":"NTFS · журнал изменений","directory_changes":"Уведомления Windows · сверка после перезапуска","reconcile":"Периодическая сверка каталогов"})[view.result.mechanism] || "Источник уточняется" }
        Txt { visible: !!view.result.physical; Layout.fillWidth: true; color: Theme.muted
            text: "Выделено на диске: "+view.bytes(view.result.physical?.bytes) +
                (view.result.physical?.unknown ? " · без измерения для "+view.result.physical.unknown+" файлов" : "") }
        Txt { Layout.fillWidth: true; size: 13; color: Theme.muted
            text: "Размер области суммирует логические размеры файлов. Защищённые каталоги и точки повторной обработки исключены." }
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
