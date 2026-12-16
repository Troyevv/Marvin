import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    objectName: "flightEngineering"
    property var ships: []
    property var plans: []
    property var ship: ({})
    property var plan: ({})
    property var slot: ({})
    property var options: ({})
    property var targets: []
    property var materials: []
    property var progress: []
    property var detail: ({})
    property var decision: null
    property var command: null
    property string pilot: ""
    property string tab: "Обзор"
    property string pending: ""
    property string action: ""
    property string error: ""
    property int focusRevision: 0
    property bool missingOnly: false
    property bool editing: false
    readonly property var choice: (options.options || [])[blueprints.currentIndex] || ({})
    readonly property var effects: choice.effects || []
    readonly property var engineerList: choice.engineers || []
    readonly property var selectedPlan: !!plan.plan_id
    readonly property bool narrow: width < 820

    function request(verb, fields) {
        error = ""
        action = verb
        pending = panel.engineeringRequest(verb, fields || {})
    }
    function overview() { request("overview") }
    function resetEditor() {
        plan = ({}); targets = []; detail = ({}); materials = []; progress = []
        slot = ({}); options = ({}); decision = null; editing = false
    }
    function pickShip(i) { resetEditor(); ship = ships[i] || ({}); tab = "Обзор" }
    function pickSlot(i) {
        slot = (ship.slots || [])[i] || ({})
        options = ({})
        if (slot.slot) request("options", {ship_id:ship.ship_id, slot_id:slot.slot})
    }
    function openPlan(p) {
        resetEditor()
        plan = p
        ship = ships.find(s => s.ship_id === p.ship_id) || ({ship_id:p.ship_id, name:p.ship_id})
        tab = "План"
        request("detail", {plan_id:p.plan_id, section:"configuration"})
    }
    function prepare(cmd) {
        command = cmd
        request("preview", {body:JSON.stringify(cmd), pilot:pilot})
    }
    function transition(op) {
        const cmd = {op:op, plan_id:plan.plan_id, expected_revision:plan.revision}
        if (op === "select") cmd.expected_focus_revision = focusRevision
        prepare(cmd)
    }
    function addTarget() {
        const t = {slot_id:slot.slot, expected_module_symbol:options.module_symbol,
            snapshot_id:options.snapshot_id, blueprint_id:choice.blueprint_id, grade:grade.currentIndex+1}
        if (effect.currentIndex === 1) t.experimental_effect_id = null
        if (effect.currentIndex > 1) t.experimental_effect_id = effects[effect.currentIndex-2]
        if (engineer.currentIndex > 0) t.engineer = engineerList[engineer.currentIndex-1].name
        targets = targets.filter(v=>v.slot_id!==t.slot_id).concat([t])
    }
    function save() {
        if (plan.plan_id) prepare({op:"edit_targets", plan_id:plan.plan_id, expected_revision:plan.revision,
            catalog_version:options.catalog_version || plan.catalog_version, targets:targets})
        else prepare({op:"create", title:titleInput.text.trim(), priority:priority.value, ship_id:ship.ship_id,
            catalog_version:options.catalog_version, targets:targets})
    }
    function effectLabel(id) {
        return ({"special_engine_overloaded":"Drag Drives", "special_fsd_heavy":"Mass Manager"})[id] || id || "Без эффекта"
    }
    function statusLabel(status) {
        return ({"draft":"Черновик","active":"Активен","paused":"На паузе","cancelled":"Отменён",
            "blocked":"Заблокирован","completed":"Завершён","revalidating":"Сверка"})[status] || ""
    }
    Component.onCompleted: overview()
    Connections {
        target: panel
        function onEngineeringResult(ticket, r) {
            if (ticket !== root.pending) return
            root.pending = ""
            if (r.error) {root.error=r.error; root.decision=null; return}
            if (root.action === "overview") {
                const previous = root.plan.plan_id
                const shipId = root.ship.ship_id
                if (root.pilot !== r.pilot) root.resetEditor()
                root.pilot = r.pilot
                root.ships = r.ships || []; root.plans = r.plans || []; root.focusRevision = r.focus_revision
                root.ship = root.ships.find(s=>s.ship_id===shipId) || root.ships.find(s=>s.current) || root.ships[0] || ({})
                const p = root.plans.find(p=>p.plan_id===previous)
                if (p) root.openPlan(p)
            } else if (root.action === "options") {
                root.options=r; blueprints.currentIndex=0; grade.currentIndex=4; effect.currentIndex=0; engineer.currentIndex=0
            } else if (root.action === "preview") root.decision = r
            else if (root.action === "apply") {
                root.decision=null; root.editing=false; root.plan={plan_id:r.plan_id}; root.overview()
            } else if (root.action === "detail") {
                root.detail=r; root.plan=r.plan
                if (r.section === "configuration") {
                    root.targets=r.targets || []
                    root.request("detail",{plan_id:r.plan.plan_id,section:"progress"})
                } else if (r.section === "progress") {
                    root.progress=r.progress || []
                    root.request("detail",{plan_id:r.plan.plan_id,section:"materials"})
                } else if (r.section === "materials") root.materials=r.materials || []
            }
        }
    }

    component Heading: Txt { Layout.fillWidth:true; size:20; strong:true; color:FlightTheme.paper }
    component Caption: Txt { Layout.fillWidth:true; size:14; color:FlightTheme.muted }
    component Sheet: Rectangle {
        default property alias childrenContent: sheetContent.data
        Layout.fillWidth:true; implicitHeight:sheetContent.implicitHeight+26
        color:FlightTheme.well; border.color:FlightTheme.edge; radius:8
        ColumnLayout { id:sheetContent; x:14; y:13; width:parent.width-28; spacing:8 }
    }
    ColumnLayout {
        anchors.fill:parent; spacing:8
        Flow {
            Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:5
            Repeater {
                model:["Обзор","План","Материалы","Инженеры"]
                FlightButton {
                    required property string modelData
                    text:modelData; selected:root.tab===modelData
                    onClicked:root.tab=modelData
                }
            }
        }
        Flickable {
            Layout.fillWidth:true; Layout.fillHeight:true; clip:true; contentWidth:width
            contentHeight:body.implicitHeight+12; boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:MarvinScrollBar {}
            ColumnLayout {
                id:body; width:parent.width-12; spacing:10
                RowLayout {
                    Heading {text:root.plan.title || "Инженерия корабля"; size:26}
                    FlightButton {text:"Обновить";enabled:!root.pending;onClicked:root.overview()}
                }
                Caption {visible:!!root.error;text:root.error;color:FlightTheme.caution}
                Caption {visible:!!root.pending;text:"Сверка с EDGPT…"}
                Sheet {
                    visible:!!root.decision
                    Heading {text:root.decision?.title || ""}
                    Caption {text:root.decision?.details || ""}
                    RowLayout {
                        FlightButton {text:"Подтвердить";enabled:!root.pending;onClicked:{
                            const d=root.decision
                            root.request("apply",{body:JSON.stringify(root.command),pilot:root.pilot,
                                key:d.key,proposed_id:d.proposed_id,digest:d.digest,deadline:d.deadline})
                        }}
                        FlightButton {text:"Назад";onClicked:root.decision=null}
                    }
                }
                ColumnLayout {
                    visible:root.tab==="Обзор" && !root.decision
                    Layout.fillWidth:true
                    Sheet {
                        RowLayout {
                            Layout.fillWidth:true
                            ShipHologram {Layout.preferredWidth:Math.min(190,body.width*.31); Layout.preferredHeight:110;
                                symbol:root.ship.silhouette || "unknown";model:root.ship.model || ""}
                            ColumnLayout {
                                Heading {text:root.ship.name || "Нет наблюдавшихся кораблей"}
                                Caption {text:root.ship.model || "Дождитесь LoadGame и Loadout в Journal."}
                                Choice {Layout.fillWidth:true; model:root.ships.map(s=>s.name+" · "+s.ship_id)
                                    currentIndex:root.ships.findIndex(s=>s.ship_id===root.ship.ship_id);onActivated:i=>root.pickShip(i)}
                            }
                        }
                    }
                    Heading {text:"Планы"}
                    Repeater {
                        model:root.plans
                        FlightButton {
                            required property var modelData
                            required property int index
                            objectName:"engineeringPlan_"+index
                            text:modelData.title+" · "+root.statusLabel(modelData.status)+(modelData.selected?" · HUD":"")
                            onClicked:root.openPlan(modelData)
                        }
                    }
                    Flow {
                        Layout.fillWidth:true;Layout.preferredHeight:childrenRect.height;spacing:6
                        FlightButton {text:"Создать план"; enabled:!!root.ship.ship_id
                            onClicked:{root.resetEditor();root.tab="План";root.editing=true;titleInput.text="";root.pickSlot(0)}}
                        FlightButton {text:"Оснащение корабля";onClicked:panel.openFlightSectionDetail("ship")}
                    }
                }
                ColumnLayout {
                    visible:root.tab==="План" && !root.decision
                    Layout.fillWidth:true
                    Caption {text:(root.ship.name || "")+(root.plan.status?" · "+root.statusLabel(root.plan.status):"")}
                    Sheet {
                        visible:root.editing
                        Heading {text:root.selectedPlan?"Редактирование целей":"Новый план"}
                        TextField {id:titleInput;visible:!root.selectedPlan;Layout.fillWidth:true;maximumLength:100;placeholderText:"Название плана"}
                        RowLayout {visible:!root.selectedPlan;Caption {text:"Приоритет"} SpinBox {id:priority;from:0;to:100}}
                        Choice {Layout.fillWidth:true;model:(root.ship.slots || []).map(s=>s.title+" "+(s.rating||"")+" · "+s.slot)
                            currentIndex:(root.ship.slots || []).findIndex(s=>s.slot===root.slot.slot);onActivated:i=>root.pickSlot(i)}
                        Caption {visible:!!root.options.reason;text:root.options.reason || ""}
                        Choice {id:blueprints;visible:count>0;Layout.fillWidth:true;model:(root.options.options || []).map(o=>o.name)}
                        RowLayout {
                            visible:!!root.choice.blueprint_id;Layout.fillWidth:true
                            Choice {id:grade;model:["G1","G2","G3","G4","G5"];implicitWidth:80}
                            Choice {id:effect;Layout.fillWidth:true;model:["Сохранить эффект","Без эффекта"].concat(root.effects.map(root.effectLabel))}
                        }
                        Choice {id:engineer;visible:!!root.choice.blueprint_id;Layout.fillWidth:true
                            model:["Подобрать инженера"].concat(root.engineerList.map(e=>e.name+" · до G"+e.max_grade))}
                        FlightButton {text:"Добавить цель слота";enabled:!!root.choice.blueprint_id && !root.pending;onClicked:root.addTarget()}
                    }
                    GridLayout {
                        Layout.fillWidth:true;columns:root.narrow?1:2;columnSpacing:12;rowSpacing:8
                        ColumnLayout {
                            Layout.fillWidth:true;Layout.alignment:Qt.AlignTop
                            Repeater {
                                model:root.targets
                                Sheet {
                                    required property var modelData
                                    readonly property var mod:(root.ship.slots || []).find(s=>s.slot===modelData.slot_id) || ({})
                                    readonly property var state:root.progress.find(p=>p.slot_id===modelData.slot_id) || ({})
                                    Heading {text:(mod.title || modelData.slot_id)+" "+(mod.rating || "")}
                                    Caption {text:(state.engineer?.name || modelData.engineer || "Подбор инженера")+" · "+modelData.blueprint_id}
                                    RowLayout {
                                        Layout.fillWidth:true
                                        Repeater {
                                            model:5
                                            Rectangle {
                                                required property int index
                                                readonly property int g:index+1
                                                readonly property bool targetGrade:g===modelData.grade
                                                Layout.fillWidth:true;implicitHeight:32;radius:4
                                                color:targetGrade?Theme.selected:FlightTheme.surface
                                                border.color:targetGrade?FlightTheme.ink:g<=(mod.level || 0)?FlightTheme.good:FlightTheme.edge
                                                Txt {anchors.centerIn:parent;size:13;strong:true;text:"G"+parent.g+
                                                    (parent.targetGrade?" ◆":parent.g===mod.level?" ●":parent.g<(mod.level || 0)?" ✓":"")}
                                            }
                                        }
                                    }
                                    Caption {text:root.effectLabel(mod.effect_id)+"   →   "+
                                        root.effectLabel("experimental_effect_id" in modelData?modelData.experimental_effect_id:mod.effect_id)}
                                    Caption {visible:!!state.reasons?.length;text:(state.reasons || []).join(" · ");color:FlightTheme.caution}
                                    FlightButton {visible:root.editing;text:"Убрать цель";onClicked:root.targets=root.targets.filter(t=>t.slot_id!==modelData.slot_id)}
                                }
                            }
                        }
                        Sheet {
                            visible:root.selectedPlan;Layout.alignment:Qt.AlignTop
                            Heading {text:"Сравнение характеристик"}
                            Repeater {
                                model:root.progress.reduce((rows,p)=>rows.concat(p.comparison || []),[])
                                Caption {required property var modelData;text:modelData.label+" · "+FlightTheme.number(modelData.before," "+modelData.unit)+"  →  "+FlightTheme.number(modelData.after," "+modelData.unit)}
                            }
                            Caption {visible:!root.progress.some(p=>p.comparison?.length);text:"Для выбранной конфигурации прогноз ещё не подтверждён."}
                            Heading {text:root.detail.deficit==null?"Дефицит неизвестен":"Не хватает "+root.detail.deficit+" ед."}
                            Caption {text:root.detail.next_action || ""}
                            FlightButton {text:"Проверить материалы";onClicked:root.tab="Материалы"}
                        }
                    }
                    Flow {
                        Layout.fillWidth:true;Layout.preferredHeight:childrenRect.height;spacing:6
                        FlightButton {visible:root.editing;text:"Проверить изменения";enabled:!!root.targets.length && (root.selectedPlan || !!titleInput.text.trim());onClicked:root.save()}
                        FlightButton {visible:!root.editing && root.selectedPlan && root.plan.status!=="cancelled";text:"Изменить цели";onClicked:{root.editing=true;root.pickSlot(0)}}
                        Repeater {
                            model:root.editing?[]:({"draft":[["activate","Активировать"],["cancel","Отменить план"]],
                                "active":[["select","Выбрать для HUD"],["pause","Пауза"],["cancel","Отменить план"]],
                                "paused":[["resume","Возобновить"],["release_reserve","Освободить резерв"],["cancel","Отменить план"]]})[root.plan.status] || []
                            FlightButton {
                                required property var modelData
                                visible:!(modelData[0]==="select" && root.plan.selected) && !(modelData[0]==="release_reserve" && !root.plan.reserve_held)
                                text:modelData[1];enabled:!root.pending;onClicked:root.transition(modelData[0])
                            }
                        }
                    }
                }
                ColumnLayout {
                    visible:root.tab==="Материалы" && !root.decision;Layout.fillWidth:true
                    Heading {text:"Потребность и резерв"}
                    Caption {text:root.selectedPlan?(root.detail.exact?"Расчёт по подтверждённым уровням":"Частичный расчёт"):"Выберите план на вкладке «Обзор»."}
                    FlightButton {text:"Только недостающие";selected:root.missingOnly;onClicked:root.missingOnly=!root.missingOnly}
                    Repeater {
                        model:[["Raw","Сырьё"],["Manufactured","Произведённые"],["Encoded","Данные"]]
                        Sheet {
                            required property var modelData
                            Heading {text:modelData[1]}
                            Repeater {
                                model:root.materials.filter(r=>r.category===modelData[0] && (!root.missingOnly || r.deficit===null || r.deficit>0))
                                ColumnLayout {
                                    required property var modelData
                                    Layout.fillWidth:true
                                    Txt {Layout.fillWidth:true;strong:true;text:modelData.name;color:modelData.deficit>0?FlightTheme.caution:FlightTheme.paper}
                                    Caption {text:"Нужно "+modelData.needed+" · запас "+(modelData.stock??"—")+" · чужой резерв "+modelData.other_reserve+
                                        " · доступно "+(modelData.available??"—")+" · дефицит "+(modelData.deficit??"—")}
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    visible:root.tab==="Инженеры" && !root.decision;Layout.fillWidth:true
                    Heading {text:"Инженеры модуля"}
                    Choice {Layout.fillWidth:true;model:(root.ship.slots || []).map(s=>s.title+" "+(s.rating || "")+" · "+s.slot)
                        currentIndex:(root.ship.slots || []).findIndex(s=>s.slot===root.slot.slot);onActivated:i=>root.pickSlot(i)}
                    Caption {visible:!root.engineerList.length;text:root.options.reason || "Выберите слот для подбора инженера."}
                    Repeater {
                        model:root.engineerList
                        Sheet {
                            required property var modelData
                            Heading {text:modelData.name+" · G"+modelData.max_grade}
                            Caption {text:modelData.system+" · "+modelData.base+" · "+(modelData.access || "Доступ неизвестен")}
                            Caption {text:modelData.unlock || "Условия открытия требуют сверки."}
                        }
                    }
                }
            }
        }
    }
}
