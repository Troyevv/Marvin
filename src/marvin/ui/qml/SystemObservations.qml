import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var inspection
    readonly property string category: inspection.category
    readonly property var snapshot: inspection.result.snapshot || ({})
    readonly property var rows: inspection.result.items || []
    readonly property var sources: inspection.result.failed_attempt?.sources || snapshot.sources || []
    readonly property var h: panel.hardware
    readonly property var labels: ({physical:"Физические накопители", reliability:"Показатели надёжности", volumes:"Логические разделы",
        lhm:"Датчики Marvin · LibreHardwareMonitorLib", nvtemp:"Датчик NVIDIA", iphelper:"Таблица подключений Windows", adapter:"Сетевые адаптеры",
        board:"Материнская плата",bios:"BIOS",dimm:"Модули памяти",monitor:"Активные мониторы",pnp:"Устройства PnP",
        os:"Windows",computer:"Система",processor:"Процессор",display:"Видеоадаптеры",dxgi:"Видеопамять",service:"Службы",
        scheduled:"Планировщик",event:"Системный журнал",startup:"Автозагрузка",ping:"Проверка связи",tcp:"TCP",udp:"UDP"})
    readonly property var states: ({up:"Подключён",down:"Отключён",disconnected:"Отключён",notpresent:"Отсутствует",disabled:"Выключен",
        dormant:"Ожидание",lowerlayerdown:"Нет связи",unknown:"Неизвестно",running:"Работает",stopped:"Остановлена",paused:"Приостановлена",
        startpending:"Запускается",stoppending:"Останавливается",ready:"Готово",queued:"В очереди",auto:"Автоматически",manual:"Вручную",
        success:"Есть ответ",timedout:"Время истекло",destinationhostunreachable:"Узел недоступен",established:"Установлено",
        listen:"Ожидание",listening:"Ожидание",bound:"Привязан",timewait:"Ожидание закрытия",closewait:"Закрывается",
        synsent:"Запрос отправлен",synrecv:"Запрос получен",synreceived:"Запрос получен",finwait1:"Завершение",finwait2:"Завершение",
        closing:"Закрывается",closed:"Закрыто",lastack:"Подтверждение закрытия",deletetcb:"Завершено"})
    function status(s) { return states[String(s||"").toLowerCase().replace(/[_ ]/g,"")] || (s ? "Другое состояние" : "") }
    function metric(r, name) { return r?.metrics?.find(m => m.name === name)?.value ?? null }
    function rate(v) { return v == null ? "—" : (v / 1048576).toLocaleString(Qt.locale("ru_RU"), "f", 2) + " МиБ/с" }
    function group(r) {
        let path = String(r.sensor_group || r.name || "").toLowerCase()
        if (/cpu|amdzen|intelcpu|amdcpu/.test(path)) return "Процессор"
        if (/gpu|nvidia|radeon/.test(path) || r.source==="nvtemp") return "Видеокарта"
        if (/nvme|hdd|ssd/.test(path)) return "Накопитель"
        return "Плата и периферия"
    }
    function sensorReason() {
        let reason = sources.find(s=>s.source==="lhm")?.issues?.[0] || cpu.cpuTempReason
        if (reason==="component_missing") return "Для датчиков процессора и платы установите компонент Marvin."
        if (reason==="driver_unavailable") return "Драйвер PawnIO недоступен. Проверьте состояние, версию и образ драйвера."
        if (reason==="component_incompatible") return "Версия компонента датчиков несовместима с Marvin."
        if (reason==="stale") return "Срок действия показания CPU истёк. Ожидаем новое измерение."
        if (reason==="access_denied") return "Windows запретила чтение аппаратных показаний."
        if (reason==="no_sensor") return "Компонент не получил температуру CPU от этого оборудования."
        return reason ? "Температура CPU недоступна. Причина указана в диагностике." : "Ожидаем температуру CPU."
    }
    function startupOrigin(location) {
        const s = String(location||"").toLowerCase()
        if (s.startsWith("hklm") || s.includes("common startup")) return "Все пользователи"
        if (s.startsWith("hkcu") || s.startsWith("hku") || s.includes("startup")) return "Пользователь Windows"
        return "При входе в Windows"
    }
    function role(r) { return ({system:"Windows",user:"Пользовательский",recovery:"Восстановление",service:"Служебный"})[r.volume_role] || "Назначение неизвестно" }
    function inkRole(r) { return ({system:Theme.blue,user:Theme.green,recovery:Theme.amber})[r.volume_role] || Theme.muted }
    function endpoint(addr,port) { return addr ? (addr.includes(":") ? "["+addr+"]" : addr) + (port==null?"":":"+port) : "—" }
    readonly property var saved: inspection.result.cpuReading || ({})
    readonly property var cpu: inspection.result.failed_attempt ? ({}) :
        saved.cpuTempMeasuredAt > (h.cpuTempMeasuredAt || 0) && !inspection.result.stale
            && (!inspection.result.monitoring || !h.measuredAt || h.measuredAt - saved.cpuTempMeasuredAt < 45) ? saved : h
    readonly property var cpuTemp: cpu.cpuTemp
    readonly property var gpuSensor: inspection.result.gpuReading || ({})
    readonly property var gpuTemp: h.gpuTemp ?? gpuSensor.gpuTemp
    function temperature(value) {
        return value == null ? "—" : Number(value.toFixed(2)) + " °C"
    }
    function sensorLabel(label, time) {
        return label + (time ? " · " + Theme.observationTime(time) : "")
    }
    readonly property bool disk: category==="storage"
    readonly property var devices: rows.filter(r=>r.source==="physical")
    readonly property var volumes: rows.filter(r=>r.kind==="volume")
    readonly property bool thermal: category==="temperatures"
    objectName: "observations-"+category
    spacing: 10

    GridLayout {
        visible: page.thermal || page.category==="adapters" || page.category==="resources"
        Layout.fillWidth: true; columns: width < 450 ? 1 : 2; uniformCellWidths: true
        Repeater {
            model: !parent.visible ? [] : page.thermal ? [
                [page.sensorLabel(page.cpu.cpuTempSensor ? "CPU · "+page.cpu.cpuTempSensor : "Температура CPU", page.cpu.cpuTempMeasuredAt*1000),page.temperature(page.cpuTemp),"cpu"],
                [page.sensorLabel("Температура GPU",page.h.gpuTemp!=null?page.h.measuredAt*1000:page.gpuSensor.gpuTempMeasuredAt*1000),page.temperature(page.gpuTemp),"graphics-card"]]
                : page.category==="adapters" ? [["Входящий трафик · всего", page.rate(page.h.netRx),"download-simple"],["Исходящий трафик · всего",page.rate(page.h.netTx),"arrow-square-out"]]
                : [["ОЗУ используется",inspection.bytes(page.h.ramUsed),"memory"],["Время работы",page.h.uptime || "—","clock"]]
            SummaryCard { required property var modelData; Layout.fillWidth:true; title:modelData[0];value:modelData[1];glyph:modelData[2] }
        }
    }
    Loader { active:page.thermal;visible:active;Layout.fillWidth:true;sourceComponent:SensorComponent {} }
    Notice { Layout.fillWidth:true; visible:page.thermal && page.cpuTemp==null; message:page.sensorReason() }
    Repeater {
        model: page.thermal ? [...new Set(page.rows.map(r=>page.group(r)))] : []
        Card {
            id:sensorGroup
            required property string modelData
            Layout.fillWidth:true
            SectionTitle {
                title:sensorGroup.modelData; glyph:"thermometer"
                subtitle: Theme.observationTime(page.rows.find(r=>page.group(r)===sensorGroup.modelData)?.observed_at)
            }
            Repeater {
                model:page.rows.filter(r=>page.group(r)===sensorGroup.modelData)
                RowLayout { required property var modelData; Layout.fillWidth:true
                    Txt { Layout.fillWidth:true; text:modelData.name; color:Theme.muted }
                    Txt { text:(modelData.metrics||[]).map(inspection.measurement).join(" · ");strong:true }
                }
            }
        }
    }
    function value(v, unit = "") { return v == null || v === "" ? "Не указано" : v + unit }
    function properties(r) {
        const d = r.dimm, p = r.pnp
        const vendor = ["Производитель", r.manufacturer]
        switch (r.source) {
        case "computer": return [vendor]
        case "os": return [["Версия", r.version]]
        case "board": return [vendor, ["Ревизия", r.version]]
        case "bios": return [vendor, ["Версия", r.version], ["Дата выпуска", r.bios_date]]
        case "processor": return [vendor, ["Сокет", r.socket]]
        case "monitor": return [["Код производителя", r.manufacturer], ["Код модели", r.monitor?.product_code],
                                ["Год выпуска", r.monitor?.manufacture_year]]
        case "dimm": return [vendor, ["Банк", d.bank], ["Форм-фактор", d.form_factor],
            ["Тип", d.memory_type], ["Ширина данных", d.data_width_bits, " бит"],
            ["Скорость модуля", d.speed_mt_s, " МТ/с"], ["Настроено", d.configured_mt_s, " МТ/с"]]
        case "pnp": return [["Класс", p.device_class], ["Состояние Windows", p.status], ["Код проблемы", p.problem_code], vendor]
        case "display": return [vendor, ["Драйвер", r.version]]
        case "physical": return [["Производитель", r.physical?.manufacturer], ["Тип", r.physical?.media_type],
                                 ["Шина", r.physical?.bus_type], ["Прошивка", r.physical?.firmware]]
        case "adapter": return [["Модель", r.adapter?.model], ["Драйвер", r.adapter?.driver_version],
                                ["Поставщик", r.adapter?.driver_provider]]
        default: return []
        }
    }
    component Fields: GridLayout {
        required property var fields
        Layout.fillWidth: true
        columns: width < 300 ? 1 : width < 540 ? 2 : width < 680 ? 3 : 4
        uniformCellWidths: true; columnSpacing: 14; rowSpacing: 8
        Repeater {
            model: parent.fields
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 2
                Txt { Layout.fillWidth:true; text:modelData[0]; size:13; color:Theme.muted }
                Txt { Layout.fillWidth:true; text:page.value(modelData[1],modelData[2] || "")
                    color:modelData[1] == null ? Theme.muted : Theme.text }
            }
        }
    }
    Repeater {
        model: page.category === "hardware" ? [...new Set(page.rows.map(r=>r.source))] : []
        Card {
            id: groupCard
            required property string modelData
            readonly property var records: page.rows.filter(r => r.source === modelData)
            Layout.fillWidth: true; pad: 16
            SectionTitle {
                Layout.fillWidth: true
                title: page.labels[groupCard.modelData] || groupCard.modelData
                glyph: ({processor:"cpu",monitor:"monitor",dimm:"memory",bios:"gear-six",pnp:"plugs-connected",
                         board:"stack",computer:"desktop",os:"desktop"})[groupCard.modelData] || "info"
            }
            Repeater {
                model: groupCard.records
                ColumnLayout {
                    required property var modelData
                    required property int index
                    readonly property var r: modelData
                    readonly property var driver: r.pnp
                    Layout.fillWidth: true; spacing: 8
                    Rectangle { visible:index > 0; Layout.fillWidth:true; implicitHeight:1; color:Theme.border }
                    Txt { visible:r.source !== "bios"; Layout.fillWidth:true; strong:true
                        text:(r.dimm ? (r.dimm.slot ? "Слот " + r.dimm.slot : "Слот неизвестен") + "   ·   " : "") + (r.name || "Модель не указана") }
                    Txt { visible:!!text; Layout.fillWidth:true; color:Theme.blue; strong:true
                        text:(r.metrics || []).map(m => r.source === "processor" && m.name === "clock"
                            ? "Макс. частота · " + page.value(m.value," МГц") : inspection.measurement(m)).join("    ") }
                    Fields { fields: page.properties(r) }
                    Txt { visible:!!driver?.driver_reason; Layout.fillWidth:true; color:Theme.muted
                        text:visible ? "Драйвер · " + inspection.reason(driver.driver_reason) : "" }
                    Fields {
                        visible:!!driver && !driver.driver_reason
                        fields:visible ? [["Драйвер", r.version], ["Поставщик",driver.driver_provider],
                            ["Дата драйвера",driver.driver_date], ["Подпись по данным Windows",
                            driver.signed == null ? null : driver.signed ? "Есть" : "Нет"]] : []
                    }
                }
            }
        }
    }
    component Partition: RowLayout {
        required property var volume
        Layout.fillWidth:true
        Glyph { symbol:"hard-drives";color:page.inkRole(volume) }
        ColumnLayout { Layout.fillWidth:true
            Txt { Layout.fillWidth:true;strong:true;text:(volume.drive_letter || "Раздел без буквы")+"  ·  "+page.role(volume) }
            Txt { color:Theme.muted;text:inspection.bytes(page.metric(volume,"free"))+" свободно из "+inspection.bytes(page.metric(volume,"capacity")) }
            Bar { Layout.fillWidth:true; visible:page.metric(volume,"capacity")>0 && page.metric(volume,"free")!=null
                value:visible ? 100*(1-page.metric(volume,"free")/page.metric(volume,"capacity")) : 0
                ink: value>=90 && ["system","user"].includes(volume.volume_role) ? Theme.danger : page.inkRole(volume) }
        }
    }
    Repeater {
        model:page.disk?page.devices:[]
        Card {
            id:device
            required property var modelData
            readonly property var extended: {
                const key = modelData.device_id
                if (!key || page.devices.filter(r=>r.device_id===key).length !== 1) return null
                const matches = page.rows.filter(r=>r.source==="reliability" && r.device_id===key)
                return matches.length === 1 ? matches[0] : null
            }
            Layout.fillWidth:true
            RowLayout {
                Layout.fillWidth:true
                Tile { glyph:"hard-drives"; ink:Theme.blue }
                SectionTitle { Layout.fillWidth:true;title:device.modelData.name || "Модель не указана";subtitle:inspection.bytes(page.metric(device.modelData,"capacity")) }
            }
            Fields { fields:page.properties(device.modelData) }
            StatusLabel { label:"Состояние по Windows · "+({Healthy:"Исправен",Warning:"Предупреждение",Unhealthy:"Неисправен"})[device.modelData.health]
                visible:!!device.modelData.health && device.modelData.health!=="Unknown";ink:device.modelData.health==="Healthy"?Theme.green:Theme.amber;glyph:"shield-check" }
            Txt { visible:!device.modelData.health || device.modelData.health==="Unknown"; text:"Windows не сообщила состояние";color:Theme.muted }
            readonly property bool hasCounters: (extended?.metrics||[]).some(m=>m.value!=null)
            Txt { Layout.fillWidth:true; visible:!device.hasCounters
                text:(device.extended?.metrics||[]).some(m=>m.reason==="access_denied") ?
                    "Windows запретила чтение счётчиков надёжности этого накопителя." : "Расширенные показатели надёжности не получены."
                color:Theme.amber }
            Repeater { model:device.hasCounters ? device.extended.metrics : []; Txt { required property var modelData; Layout.fillWidth:true;text:inspection.measurement(modelData) } }
            Repeater { model:page.volumes.filter(r=>r.disk_number!=null && r.disk_number===device.modelData.disk_number)
                Partition { required property var modelData;volume:modelData } }
        }
    }
    Repeater {
        model:page.disk?page.volumes.filter(r=>r.disk_number==null || !page.devices.some(d=>d.disk_number===r.disk_number)):[]
        Card { required property var modelData;Layout.fillWidth:true; Partition { volume:modelData }
            Txt {text:"Физический накопитель не сопоставлен";color:Theme.muted} }
    }
    Repeater {
        model:!page.disk && !page.thermal && page.category !== "hardware" ? page.rows : []
        Card {
            id:entry
            required property var modelData
            property var r:modelData
            readonly property bool adapter:r.kind==="adapter"
            readonly property bool conn:["tcp","udp"].includes(r.kind)
            readonly property bool event:r.kind==="event"
            readonly property string badge: event ? (["","Критическое","Ошибка","Предупреждение","Информация","Подробно"][r.level]||"") : page.status(r.state)
            readonly property color ink: event ? (r.level<=2?Theme.danger:r.level===3?Theme.amber:Theme.blue) :
                ["Up","Running","Success","ESTABLISHED","Established"].includes(r.state) ? Theme.green : (r.state?Theme.muted:Theme.blue)
            readonly property string kindName: r.virtual===true?"Виртуальный адаптер":r.virtual===false?"Физический адаптер":"Сетевой адаптер"
            Layout.fillWidth:true;pad:12;spacing:6
            RowLayout {
                Layout.fillWidth:true
                Tile { glyph:entry.adapter ? (entry.r.virtual?"stack":({ethernet:"ethernet",wifi:"wifi",bluetooth:"bluetooth"})[entry.r.medium]||"plugs-connected")
                    : ({os:"desktop",computer:"monitor",cpu:"cpu",graphics:"graphics-card",memory:"memory",tcp:"link",udp:"link",ping:"pulse",service:"gear-six",scheduled_task:"clock",event:"flag",startup:"power",application:"package",process:"cpu"})[entry.r.kind]||"info";ink:entry.ink }
                ColumnLayout {
                    Layout.fillWidth:true;spacing:2
                    Txt { Layout.fillWidth:true;strong:true;wrapMode:Text.WrapAnywhere;text:entry.conn?page.endpoint(entry.r.local_address,entry.r.local_port):
                        entry.r.kind==="scheduled_task"?entry.r.name.split("\\").pop():entry.r.display_name||entry.r.name||"Модель не указана" }
                    Txt { Layout.fillWidth:true;visible:!!text;color:Theme.muted;size:13;wrapMode:Text.WrapAnywhere
                        text:entry.adapter?entry.kindName:entry.r.source==="display"?"Видеокарта":entry.conn ? entry.r.name+"   ·   PID "+(entry.r.pid??"—") :
                            entry.event?"Событие "+entry.r.event_id+"   ·   "+Theme.observationTime(entry.r.event_time):
                            entry.r.kind==="startup"?page.startupOrigin(entry.r.location):entry.r.kind==="ping"?(entry.r.name==="127.0.0.1"?"Локальный компьютер":"Шлюз по умолчанию"):
                            [entry.r.manufacturer,entry.r.version,entry.r.publisher,page.status(entry.r.start_mode)].filter(Boolean).join(" · ") }
                }
                Badge {visible:!!entry.badge && page.width>450;text:entry.badge;ink:entry.ink}
            }
            Fields { visible:entry.adapter || entry.r.source==="display"; fields:visible?page.properties(entry.r):[] }
            StatusLabel { visible:!!entry.badge && page.width<=450;label:entry.badge;ink:entry.ink }
            Txt { visible:entry.conn && !!entry.r.remote_address;Layout.fillWidth:true;text:"Назначение   "+page.endpoint(entry.r.remote_address,entry.r.remote_port);color:Theme.muted }
            Txt {visible:entry.adapter && entry.r.state==="Up";Layout.fillWidth:true;text:"Скорость линии   "+(page.metric(entry.r,"link_speed")==null?"—":page.metric(entry.r,"link_speed")+" Мбит/с")}
            Txt {visible:entry.adapter && entry.r.state==="Up";Layout.fillWidth:true;text:"Приём   "+page.rate(page.h.interfaces?.[entry.r.name]?.rx)+"     Передача   "+page.rate(page.h.interfaces?.[entry.r.name]?.tx);color:Theme.muted}
            Repeater {model:entry.adapter?[]:entry.r.metrics||[]; Txt { required property var modelData; Layout.fillWidth:true;text:inspection.measurement(modelData);color:Theme.muted } }
        }
    }
    Repeater {
        model: page.category==="hardware" ? page.sources.filter(s=>!s.rows && (!inspection.query || s.source===inspection.group)) : []
        Txt { required property var modelData; Layout.fillWidth:true; color:Theme.muted
            text:(page.labels[modelData.source] || modelData.source) + " · " +
                (modelData.issues.map(inspection.reason).join(", ") || "нет записей") }
    }
    Txt { visible:!!page.snapshot.completed_at && !page.rows.length && !page.thermal
            && !page.sources.some(s=>s.source===inspection.group && !s.rows);Layout.fillWidth:true;color:Theme.muted
        text:page.snapshot.status==="unavailable"?"Не удалось получить показания. Причина указана в диагностике.":inspection.query?"По выбранным условиям записей нет.":"Источник не вернул записей." }
    Disclosure {
        Layout.fillWidth:true;visible:page.sources.length>0;title:"Диагностика источников"
        Repeater { model:page.sources; Txt {required property var modelData;Layout.fillWidth:true;wrapMode:Text.WrapAnywhere
            text:(page.labels[modelData.source]||modelData.source)+"   ·   "+(modelData.issues.length?modelData.issues.map(inspection.reason).join(", "):"Доступен")+
                ((modelData.native_codes||[]).length?"   "+modelData.native_codes.join(", "):"");color:modelData.issues.length?Theme.amber:Theme.muted } }
        Repeater {model:page.disk?page.rows:[];Txt {required property var modelData;Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;text:modelData.device_id||"";color:Theme.muted}}
    }
}
