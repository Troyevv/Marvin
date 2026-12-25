import QtQuick
import QtQuick.Layouts
import "."
import "X4Reason.js" as X4

ColumnLayout {
    id: center
    objectName: "gamingX4"
    required property var host
    readonly property var info: host.dataSet.x4 || ({})
    readonly property bool installed: !!info.verified
    readonly property bool bound: !!info.root
    readonly property bool recover: !!info.recoverable?.includes(path)
    readonly property bool settings: host.tab === 2
    readonly property bool setup: !installed || !!info.update || !!info.repair
    readonly property bool ready: !host.ticket || host.action === "read"
    readonly property string path: info.root || (info.paths?.length === 1 ? info.paths[0] : installations.currentText)
    readonly property var access: [
        ["collect","Сбор данных","Получать обновления из игры."],
        ["local","Просмотр в Marvin","Показывать обзор, поиск и историю на этом компьютере."],
        ["external","ChatGPT, Sol и Dot","Передавать данные для ответов и подготовки приказов."]
    ]
    property string confirm: ""
    property string targetPath: ""
    property int section: 0
    function plan(verb) {
        targetPath = path
        confirm = verb
        host.scrollToTop()
    }
    onVisibleChanged: if (!visible) confirm = ""
    onSettingsChanged: confirm = ""
    Layout.fillWidth: true
    spacing: 12

    component Box: Card { Layout.fillWidth:true; pad:16; radius:10; spacing:11 }
    component Heading: Txt { Layout.fillWidth:true; Layout.minimumWidth:0; size:16; strong:true }
    component Note: Txt { Layout.fillWidth:true; Layout.minimumWidth:0; size:13; color:Theme.muted }
    component Action: MarvinButton { typeSize:13; implicitHeight:33; enabled:center.ready }
    component Line: Rectangle { Layout.fillWidth:true; implicitHeight:1; color:Theme.border }
    component AccessRow: SettingRow {
        id: row
        property bool granted
        signal change(bool value)
        Layout.fillWidth:true; titleSize:14; descriptionSize:12
        Switcher { objectName:row.objectName ? row.objectName+"-switch" : ""; label:row.title; checked:row.granted; enabled:center.ready
            onClicked:{ row.change(checked); checked = Qt.binding(() => row.granted) } }
    }
    Box {
        visible:!host.pickKind || !center.info.live
        GridLayout {
            Layout.fillWidth:true; columns:host.narrow ? 1 : 2
            ColumnLayout {
                Layout.fillWidth:true; spacing:4
                Heading {
                    color:center.info.live ? Theme.green : Theme.amber
                    text:"●   " + (center.info.headline || center.info.status || "Подключение") +
                         (center.info.observed ? "   ·   " + new Date(center.info.observed).toLocaleTimeString(Qt.locale("ru_RU"), "hh:mm:ss") : "")
                }
                Note { visible:!!text; text:center.info.hint || "" }
            }
            Action { visible:!center.settings && center.installed && !center.setup
                text:"Настроить доступ"; glyph:"gear-six"; onClicked:host.switchTab(2) }
        }
        ColumnLayout {
            Layout.fillWidth:true; visible:center.setup || center.settings; spacing:10
            Line {}
            Note { visible:!!center.info.otherGame; text:"Запущена игра из " + (center.info.otherGame || ""); wrapMode:Text.WrapAnywhere }
            Heading { text:center.installed ? "Marvin Gaming  " + center.info.version +
                        (center.info.update ? "   →   " + center.info.versionAvailable : "   ·   установлен") :
                        center.bound ? "Папка мода в этом профиле" :
                        center.path ? "Установка X4 найдена" : "Выберите установку X4" }
            Choice {
                id:installations
                visible: !center.bound && model.length > 1
                Layout.fillWidth:true; Layout.minimumWidth:0
                model:center.info.paths || []; currentIndex:-1
                displayText:currentIndex < 0 ? "Выберите папку игры" : currentText
            }
            Note { text:center.path || "Если Steam не нашёл игру, укажите папку с X4.exe."; wrapMode:Text.WrapAnywhere }
            Flow {
                Layout.fillWidth:true; spacing:7; visible:!center.confirm
                Action { text:"Восстановить"; visible:!!center.info.repair; onClicked:center.plan("repair") }
                Action { objectName:"x4Install"; variant:"primary"
                    visible:!center.info.repair && !!center.path && center.setup &&
                            (!center.bound || center.installed || !!center.info.missing)
                    text:center.recover ? "Проверить и подключить" : center.installed ? "Обновить мод" : "Установить мод"
                    onClicked:center.plan(center.recover ? "recover" : "install") }
                Action { visible:!center.bound && !center.info.repair; variant:"link"
                    text:center.path ? "Другая папка" : "Выбрать папку"; onClicked:host.chooseFolder(true) }
                Action { visible:center.installed && !center.info.repair
                    text:center.info.enabled ? "Отключить" : "Подключить"
                    onClicked:host.issue(center.info.enabled ? "x4_disable" : "x4_enable") }
            }
            ColumnLayout {
                visible:!!center.confirm; Layout.fillWidth:true
                Heading { text:({install:center.installed ? "Обновить и включить мод?" : "Установить мод и разрешить сбор и просмотр в Marvin?",
                    recover:"Проверить, обновить и подключить мод к этому профилю?",
                    rollback:"Вернуть предыдущую версию?", remove:"Удалить мод, DLL и данные подключения?",
                    repair:"Восстановить установку?"})[center.confirm] || "" }
                Note { visible:center.confirm === "recover"
                    text:"Только неизменённый комплект Marvin 1.10, 1.11, 1.12 или 1.13. Прежняя связь перестанет работать. Включатся сбор и локальный просмотр. Передача данных останется выключенной." }
                Note { text:"Закройте X4. Будут изменены extensions/marvin_x4 и MarvinX4.dll рядом с X4.exe. Возможна постоянная отметка modified. Используйте копию сохранения." }
                Note { text:"Загрузка DLL требует отключения Protected UI Mode для всех модов. Marvin не меняет эту настройку. Для чтения сохранений можно оставить защиту включённой." }
                Flow {
                    Layout.fillWidth:true; spacing:6
                    Action { text:"Подтвердить"; selected:true; enabled:center.ready && center.targetPath === center.path
                        onClicked:{
                            if (center.confirm === "recover")
                                host.issue("x4_install",{folder:center.targetPath,condition:{recover:true}})
                            else host.issue("x4_"+center.confirm,{folder:center.targetPath})
                            center.confirm=""
                        } }
                    Action { text:"Отмена"; onClicked:center.confirm="" }
                }
            }
            Note { visible:!!center.info.testing; text:"PR Testing   ·   Удалите мод до выхода из тестового профиля." }
        }
        ColumnLayout {
            Layout.fillWidth:true; visible:center.installed && !center.info.live && !center.setup
            Heading { text:"Настройки X4" }
            Note { visible:!center.settings; text:"Папка мода · " + center.path; wrapMode:Text.WrapAnywhere }
            Note { text:"1. Включите Marvin Gaming в расширениях. Для DLL отключите Protected UI Mode только если доверяете всем модам." }
            Note { text:"2. Перезапустите X4 и загрузите копию сохранения. Если после Alt+Tab данные устарели, вернитесь в игру и проверьте паузу." }
        }
    }

    Box {
        visible:center.settings && !!center.info.source
        Heading { text:"Доступ к игре" }
        Repeater {
            model:center.access
            AccessRow {
                required property var modelData
                objectName:"x4Access-"+modelData[0]
                readonly property int count:center.info.rights?.[modelData[0]] || 0
                title:modelData[1]
                granted:count > 0 && count === center.info.sources?.length
                description:modelData[2] + (count && !granted ? " Включено частично." : "")
                onChange:value => host.issue("x4_access",{source_id:center.info.source,right:modelData[0],enabled:value})
            }
        }
        Line {}
        Heading { text:"Приказы с подтверждением" }
        GrantRow { Layout.fillWidth:true; grantName:"operations"
            visible:!!center.info.testing && !panel.grants.some(g=>g.name==="operations" && g.enabled) }
        Note { text:center.info.testing ?
            "Выберите разрешённые действия. Для ChatGPT нужны передача данных и разрешение Operations. Каждый приказ вы подтверждаете здесь." :
            "Управление доступно только в PR Testing." }
        Repeater {
            model:center.info.permissions || []
            AccessRow {
                required property var modelData
                title:modelData.name; granted:modelData.enabled
                description:!granted ? "" : modelData.ready ? "Доступно для запроса" : "Разрешено, ожидаем готовности"
                onChange:value => host.issue("permit",{source_id:center.info.source,stream:"control",right:modelData.key,enabled:value})
            }
        }
        Note { text:"Покупка и продажа закрыты. Игра не подтвердила гарантию цены." }
        Disclosure {
            Layout.fillWidth:true; title:"Доступ по разделам"
            Note { text:"Управление содержит данные выбранных объектов из других разделов. Его передача открывает этот срез ассистентам." }
            Repeater {
                model:center.info.sources || []
                ColumnLayout {
                    id:sourceRow
                    required property var modelData
                    Layout.fillWidth:true
                    Heading { text:sourceRow.modelData.label }
                    Repeater {
                        model:center.access
                        AccessRow { required property var modelData
                            title:modelData[1]; granted:!!sourceRow.modelData.rights[modelData[0]]
                            onChange:value => host.issue("permit",{source_id:center.info.source,
                                stream:sourceRow.modelData.name,right:modelData[0],enabled:value}) }
                    }
                }
            }
        }
        Disclosure {
            Layout.fillWidth:true; title:"Диагностика и обслуживание"
            Note { text:center.info.status || "" }
            Note { visible:!!center.info.live
                text:"Для загрузки DLL нужен выключенный Protected UI Mode. Эта настройка влияет на все моды. Если после Alt+Tab данные устарели, вернитесь в X4 и проверьте паузу." }
            Note { text:"Игра · " + (center.info.link?.connected ? "есть связь" : "нет связи") +
                        "    /    Обновления · " + (center.info.link?.ticking ? "идут" : "нет") +
                        "    /    Последний сигнал · " + (center.info.link?.seconds_since_heartbeat ?? "—") + " с" }
            Repeater {
                model:center.info.sources || []
                Note { required property var modelData
                    text:modelData.label + "    /    " + modelData.status + "    /    " + (modelData.revision ?? "—") +
                        (modelData.gap ? "    /    история с пропусками" : "") }
            }
            Repeater {
                model:center.info.changes || []
                Note { required property var modelData
                    text:"№ " + modelData.revision + "   ·   " + (modelData.snapshot ? "Снимок" : "Изменения") +
                        "   ·   " + modelData.count + "\n" + modelData.changes.map(c=>c.subject+"   "+c.fields.join(", ")).join("\n") }
            }
            Flow {
                Layout.fillWidth:true; spacing:6; visible:!center.confirm && center.installed && !center.info.repair
                Action { text:"Переустановить"; onClicked:center.plan("install") }
                Action { visible:!!center.info.rollback; text:"Откатить"; onClicked:center.plan("rollback") }
                Action { text:"Удалить мод"; variant:"danger"; onClicked:center.plan("remove") }
            }
        }
    }
    readonly property var empire: info.empire || ({})
    readonly property var directory: info.directory || ({})
    readonly property var kinds: ["ships","fleet","stations","module","ware"]
    readonly property string category: host.pickKind === "fleet" ? "ships" : host.pickKind
    property var draft: ({})
    property var labels: ({})
    property string editingSession: ""
    property bool routing: false
    readonly property var priorities: ["Фоновый", "Обычный", "Критический"]
    property var need: null
    function newDelivery(shortage) {
        routing = true
        need = shortage || null
        draft = {ships:[], stations:[], ware:"", module:""}
        labels = {}
        editingSession = ""
        amount.clear()
        reserve.text = "0"
        priority.currentIndex = 1
        if (need) {
            editingSession = info.deliveries.session
            draft = {ships:[], stations:["",need.destination], ware:need.ware, module:need.module}
            const names = {}
            names["stations"+need.destination] = need.station
            names["ware"+need.ware] = need.product
            labels = names
            amount.text = String(Math.min(2147483647, need.missing))
            priority.currentIndex = 2
        }
        pick("stations")
        host.scrollToTop()
    }
    function pick(kind) {
        host.pickKind = kind
        host.pickPage = 0
        host.pickQuery = ""
        query.clear()
        host.refresh()
    }
    function edit() {
        routing = false
        const f = info.focus || {}
        draft = {ships:Array.from(f.ships || info.selected?.ships || []),
                 stations:Array.from(f.stations || info.selected?.stations || []),
                 module:f.module || "", ware:f.ware || ""}
        const names = {}
        for (const o of Array.from(info.ships || []).concat(Array.from(info.stations || []))) names[(o.kind || "") + o.key] = o.title + " · " + o.detail.split(" · ")[0]
        if (f.module && info.filters?.module) names["module"+f.module] = info.filters.module
        if (f.ware && info.filters?.ware) names["ware"+f.ware] = info.filters.ware
        labels = names
        editingSession = ""
        pick("ships")
    }
    function choose(row, slot) {
        if (!directory.session || (editingSession && editingSession !== directory.session)) return
        editingSession = directory.session
        const next = Object.assign({},draft)
        if (routing && category === "ships") {
            const ids = next.ships.slice()
            const pos = ids.indexOf(row.key)
            if (pos >= 0) ids.splice(pos,1)
            else if (ids.length < 32) ids.push(row.key)
            next.ships = ids
        } else if (slot < 0) next[category] = row.key
        else {
            const values = next[category].slice()
            const other = values.indexOf(row.key)
            if (other >= 0) values[other] = values[slot]
            values[slot] = row.key
            next[category] = routing ? values : values.filter(Boolean)
            if (category === "stations" && !routing) next.module = ""
        }
        const names = Object.assign({}, labels)
        names[category + row.key] = row.name + (row.code ? " · " + row.code : "") + (row.ordinal ? " № "+row.ordinal : "")
        labels = names
        draft = next
    }
    function createDelivery() {
        const fields = {verb:"create", ships:draft.ships.join(","), station_id:draft.stations[0],
                        destination_station_id:draft.stations[1], ware_id:draft.ware,
                        target_stock:Number(amount.text), keep:Number(reserve.text), priority:priority.currentIndex}
        if (need) fields.module_id = need.module
        host.issue("x4_delivery",{snapshot_id:editingSession, condition:fields})
    }
    function selection(kind) {
        const values = draft[kind] || []
        return (typeof values === "string" ? [values] : Array.from(values)).map(k=>labels[kind + k] || "Текущий выбор").join("  /  ") || "Автоматически"
    }
    Timer { id:searchDelay; interval:240; onTriggered:host.refresh() }

    Box {
        visible:center.installed && !center.settings && !center.setup
        GridLayout {
            visible:!host.pickKind
            Layout.fillWidth:true; columns:host.narrow ? 1 : 3; columnSpacing:14
            Repeater {
                model:[["Баланс",center.empire.balance_text || (center.empire.balance != null ? host.showValue(center.empire.balance) + " ед. X4" : "—")],
                       ["Корабли в обзоре",(center.info.ships?.length || 0) + "  из  " + (center.empire.ships ?? "—")],
                       ["Станции в обзоре",(center.info.stations?.length || 0) + "  из  " + (center.empire.stations ?? "—")]]
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth:true; Layout.minimumWidth:0; spacing:4
                    Note { text:modelData[0] }
                    Heading { text:modelData[1]; size:20 }
                }
            }
        }
        GridLayout {
            Layout.fillWidth:true; columns:host.narrow ? 1 : 2
            Note { text:host.pickKind && center.routing ? "Новая доставка   ·   Выберите две свои станции, товар и перевозчиков." :
                         host.pickKind ? "До двух кораблей и двух станций. Первый корабль используется для торговли. При смене сеанса планы без подтверждения потеряют силу." :
                         !center.info.live ? "Последний снимок. Данные могут быть устаревшими." :
                         center.empire.incomplete ? "Выборка неполная. Приказы заблокированы." :
                         "Подробности только по выбранным объектам." }
            Action { objectName:"x4Observe"; text:host.pickKind ? "Закрыть" : "Выбрать объекты"
                enabled:center.ready && (!!host.pickKind || !!center.info.live)
                glyph:host.pickKind ? "x" : "magnifying-glass"
                onClicked:host.pickKind ? center.pick("") : center.edit() }
        }
        Note { visible:!host.pickKind && !!text
            text:[center.info.filters?.module,center.info.filters?.ware].filter(Boolean).join("  ·  ") }
        Action { visible:!host.pickKind && Object.keys(center.info.focus || {}).length > 0
            text:"Вернуть автоматический выбор"; variant:"link"; onClicked:host.issue("x4_focus",{condition:{}}) }
        ColumnLayout {
            Layout.fillWidth:true; visible:!!host.pickKind; spacing:9
            GridLayout {
                visible:!center.routing
                Layout.fillWidth:true; columns:host.narrow ? 1 : 2
                Note { text:"Корабли    ·    " + center.selection("ships") + "\nСтанции    ·    " + center.selection("stations") +
                        "\nМодуль    ·    " + center.selection("module") + "      Товар    ·    " + center.selection("ware") }
                Action { objectName:"x4Apply"; text:"Применить выбор"; variant:"primary"
                enabled:center.ready && !!center.editingSession && center.directory.session === center.editingSession
                onClicked:host.issue("x4_focus",{snapshot_id:center.editingSession,condition:{
                    ships:center.draft.ships.join(","), stations:center.draft.stations.join(","),
                    module:center.draft.module,ware:center.draft.ware}}) }
            }
            ColumnLayout {
                visible:center.routing; Layout.fillWidth:true; spacing:8
                Heading { size:15; text:(center.labels["stations"+center.draft.stations?.[0]] || "Отправитель") +
                        "   →   " + (center.labels["stations"+center.draft.stations?.[1]] || "Получатель") }
                Note { text:"Товар   ·   " + (center.labels["ware"+center.draft.ware] || "Выберите товар") +
                    "\nПеревозчики   ·   " + (center.draft.ships?.length ? center.selection("ships") : "Выберите до 32 кораблей") }
                Note { visible:!!center.need; text:(center.need?.facility || "") +
                        " · перед каждым приказом Marvin уточнит дефицит на одну партию и уменьшит поставку при необходимости." }
                GridLayout {
                    Layout.fillWidth:true; columns:host.narrow ? 1 : 3; columnSpacing:12
                    ColumnLayout {
                        Note { text:center.need ? "Лимит поставки, ед." : "Цель на складе, ед." }
                        Entry { id:amount; objectName:"x4DeliveryAmount"; Layout.fillWidth:true; Layout.minimumWidth:0
                            placeholderText:"Итоговый запас"; validator:IntValidator {bottom:1; top:2147483647} }
                    }
                    ColumnLayout {
                        Note { text:"Оставить у отправителя" }
                        Entry { id:reserve; Layout.fillWidth:true; Layout.minimumWidth:0
                            validator:IntValidator {bottom:0; top:2147483647} }
                    }
                    ColumnLayout {
                        Note { text:"Приоритет" }
                        Choice { id:priority; Layout.fillWidth:true; model:center.priorities }
                    }
                }
                Note { text:"Marvin предложит приказы по очереди. Каждую погрузку и выгрузку подтверждаете вы. После достижения цели задание завершится." }
                Action { text:"Добавить в очередь"; objectName:"x4CreateDelivery"; variant:"primary"
                    enabled:center.ready && !!center.editingSession && center.directory.session === center.editingSession
                        && !!center.draft.stations?.[0] && !!center.draft.stations?.[1] && !!center.draft.ships?.length
                        && !!center.draft.ware && amount.acceptableInput && reserve.acceptableInput
                        && Number(amount.text)>0 && Number(reserve.text)>=0
                    onClicked:center.createDelivery() }
            }
            Note { visible:!!center.editingSession && center.directory.session !== center.editingSession
                text:"Проверьте связь и откройте выбор заново, если сменился сеанс."; color:Theme.amber }
            Tabs {
                readonly property var sections:!center.routing ? center.kinds : center.need ? ["stations","ships","fleet"] : ["stations","ware","ships","fleet"]
                Layout.fillWidth:true; labels:!center.routing ? ["Корабли","Флоты","Станции","Модули","Товары"] :
                    center.need ? ["Отправитель","Корабли","Флоты"] : ["Станции","Товары","Корабли","Флоты"]
                selected:sections.indexOf(host.pickKind); tabHeight:34
                onPick:i => center.pick(sections[i])
            }
            Entry {
                id:query
                objectName:"x4Search"; Layout.fillWidth:true; Layout.minimumWidth:0
                placeholderText:"Название, код, сектор или флот"; Accessible.name:placeholderText; maximumLength:128
                onTextEdited:{ host.pickQuery = text; host.pickPage = 0; searchDelay.restart() }
                onAccepted:host.refresh()
            }
            Note { visible:host.pickKind === "module"; text:"Модули наблюдаемых станций. Сначала примените новый выбор станций." }
            Note { visible:host.pickKind === "fleet"; text:"Выберите корабль из состава флота." }
            Note { text:!center.directory.session ? "Для поиска нужны связь с игрой, сбор и просмотр раздела." :
                        "Найдено " + center.directory.count + "   ·   Получено " + center.directory.loaded + " из " + center.directory.total }
            Repeater {
                model:center.directory.kind === host.pickKind && center.directory.query === query.text ? center.directory.items || [] : []
                GridLayout {
                    id:objectRow
                    required property var modelData
                    Layout.fillWidth:true; columns:host.narrow ? 1 : 2
                    ColumnLayout {
                        Layout.fillWidth:true; spacing:2
                        Heading { size:14; text:objectRow.modelData.name + (objectRow.modelData.ordinal ? "  № "+objectRow.modelData.ordinal : "") }
                        Note { visible:!!text; text:[center.category === "ware" ? "" : "Ваш объект",objectRow.modelData.code,
                            objectRow.modelData.sector,objectRow.modelData.fleet].filter(Boolean).join("  ·  ") }
                    }
                    RowLayout {
                        Repeater {
                            model:center.routing && (center.category === "ships" || (center.need && center.category === "stations")) ?
                                [0] : ["ships","stations"].includes(center.category) ? [0,1] : [-1]
                            Action {
                                required property int modelData
                                objectName:"x4Slot-"+objectRow.modelData.key+"-"+modelData
                                readonly property bool carrier:center.routing && center.category === "ships"
                                selected:carrier ? !!center.draft.ships?.includes(objectRow.modelData.key) :
                                    (modelData < 0 ? center.draft[center.category] : center.draft[center.category]?.[modelData]) === objectRow.modelData.key
                                enabled:center.ready && (!carrier || selected || center.draft.ships?.length < 32) &&
                                    !(center.routing && center.need && center.category === "stations" && center.need.destination === objectRow.modelData.key)
                                text:carrier ? (selected ? "Убрать" : "Добавить") : modelData < 0 ? "Выбрать" :
                                    center.routing ? ["Откуда","Куда"][modelData] : "Место " + (modelData+1)
                                onClicked:center.choose(objectRow.modelData,modelData)
                            }
                        }
                    }
                }
            }
            RowLayout {
                visible:!!host.pickPage || !!center.directory.more
                Action { text:"Назад"; enabled:host.pickPage > 0; onClicked:{ --host.pickPage; host.refresh() } }
                Note { text:String(host.pickPage+1) }
                Action { text:"Далее"; enabled:!!center.directory.more; onClicked:{ ++host.pickPage; host.refresh() } }
            }
        }
        Tabs {
            visible:!host.pickKind; Layout.fillWidth:true; tabHeight:36
            labels:["Внимание","Флот","Станции","Снабжение","Торговля","Приказы"]
            counts:[center.info.issues?.length || null,null,null,center.info.supply?.length || null]
            selected:center.section
            onPick:i => center.section = i
        }
        ColumnLayout {
            Layout.fillWidth:true; visible:!host.pickKind; spacing:11
            X4Deliveries { visible:center.section === 3; hub:center; Layout.fillWidth:true }
            Heading { visible:center.section === 3; text:"Дефициты в обзоре"; size:15 }
            Note { visible:center.section === 3 && observations.count > 0
                text:"Оценка для выбранных объектов без резервирования. Для каждого товара берём наибольший дефицит одной партии на станции. Корабль учитывается один раз." }
            Note { visible:center.section === 4; text:"Предложения для первого корабля в зоне радара и обмен со своими станциями. Сделки по рыночной цене закрыты." }
            Note { visible:!observations.count
                text:["В выборке нет известных причин простоя.","В выборке нет кораблей.","В выборке нет станций.",
                      "В выборке нет измеренных дефицитов. Выберите станцию и простаивающий модуль.",
                      "В выборке нет предложений. Проверьте корабль и товар.","Нет доступных записей о приказах."][center.section] }
            Repeater {
                id:observations
                model:center.info[["issues","ships","stations","supply","offers","history"][center.section]] || []
                ColumnLayout {
                    required property var modelData
                    required property int index
                    Layout.fillWidth:true; spacing:5
                    Line { visible:index>0 }
                    Heading { text:modelData.title; size:15 }
                    Note { visible:!!modelData.created; text:modelData.created ? new Date(modelData.created).toLocaleString(Qt.locale("ru_RU"), "dd.MM hh:mm:ss") : "" }
                    Note { text:modelData.detail || ""; visible:!!text }
                    Action { objectName:"x4SupplyModule"; visible:center.section === 3 && !!modelData.module && !!center.info.deliveries?.session
                        text:"Снабдить модуль"; variant:"link"; onClicked:center.newDelivery(modelData) }
                    Note { text:modelData.state ? X4.reason(modelData) : modelData.note || ""; visible:!!text
                        color:center.section === 0 || modelData.error ? Theme.amber : modelData.state === "succeeded" ? Theme.green : Theme.text }
                }
            }
        }
    }
    GridLayout {
        visible:center.installed && !center.settings && !center.setup && !host.pickKind && center.section === 0
        Layout.fillWidth:true; columns:host.narrow ? 1 : 2; columnSpacing:12
        Repeater {
            model:[1,2]
            Box {
                id:summaryCard
                required property int modelData
                Layout.preferredWidth:1; Layout.alignment:Qt.AlignTop; Layout.fillHeight:true
                readonly property bool fleet:modelData === 1
                readonly property var objects:(fleet ? center.info.ships : center.info.stations) || []
                visible:objects.length > 0
                RowLayout {
                    Layout.fillWidth:true
                    Heading { text:summaryCard.fleet ? "Флот" : "Производство" }
                    Action { text:"Подробнее"; variant:"link"; onClicked:center.section = summaryCard.modelData }
                }
                Repeater {
                    model:summaryCard.objects
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth:true; spacing:3
                        Heading { size:14; text:modelData.title }
                        Note { text:modelData.detail }
                        Note { text:modelData.note; maximumLineCount:2; elide:Text.ElideRight; color:Theme.text; visible:!!text }
                    }
                }
                Item { Layout.fillHeight:true }
            }
        }
    }
}
