import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: root
    objectName: "flightEngineering"
    property string initialGoal:""
    signal goalConsumed()
    property var materialGroups: ({})
    property var engineersRu: ({})
    property var effectsRu: ({})
    property var blueprintsRu: ({})
    property var ships: []
    property bool fleetKnown: false
    readonly property int partialDeficit: materials.reduce((sum,m)=>sum+(m.deficit || 0),0)
    readonly property bool satisfied: detail.exact===true && detail.needed===0
    readonly property string demand: typeof detail.needed==="number" ?
        (detail.exact?"":"≥ ")+detail.needed+" ед." : "Уточняется"
    readonly property string shortage: typeof detail.deficit==="number" ?
        detail.deficit+" ед." : partialDeficit>0 ? "≥ "+partialDeficit+" ед." : "Уточняется"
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
    property var pendingChange: null
    property string pilot: ""
    property string tab: "Обзор"
    property string pending: ""
    property string action: ""
    property string error: ""
    property int focusRevision: 0
    property string restoreSlot:""
    property string materialInfo: ""
    property bool missingOnly: false
    property bool editing: false
    readonly property int blueprintIndex:blueprints.currentIndex
    function chooseBlueprint(i) {blueprints.currentIndex=i}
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
    function showEngineers(slotId) {
        tab="Инженеры"
        const slots=ship.slots || []
        const targetId=slotId || slot.slot || targets[0]?.slot_id
        const i=slots.findIndex(s=>s.slot===targetId)
        if (slots.length) pickSlot(Math.max(0,i))
    }
    function openPlan(p, section, savedSlot) {
        resetEditor()
        plan = p
        ship = ships.find(s => s.ship_id === p.ship_id) || p.former_ship || ({})
        tab = section || "План"
        restoreSlot = savedSlot || ""
        request("detail", {plan_id:p.plan_id, section:"configuration"})
    }
    function prepare(cmd) {
        pendingChange = cmd
        request("preview", {body:JSON.stringify(cmd), pilot:pilot})
    }
    function transition(op) {
        const cmd = {op:op, plan_id:plan.plan_id, expected_revision:plan.revision}
        if (op === "select") cmd.expected_focus_revision = focusRevision
        prepare(cmd)
    }
    function addTarget() {
        const t = {slot_id:slot.slot, expected_module_symbol:options.module_symbol,
            snapshot_id:options.snapshot_id, blueprint_id:choice.blueprint_id, grade:choice.grades[grade.currentIndex]}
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
    function blueprintLabel(id) {
        return blueprintsRu[id] || "Модификация"
    }
    function engineerLabel(name) {
        return engineersRu[name] || name || "Инженер не выбран"
    }
    function accessLabel(id) {
        return ({"Unlocked":"Доступ открыт","Invited":"Есть приглашение","Known":"Инженер известен",
                 "Unknown":"Доступ неизвестен"})[id] || "Доступ неизвестен"
    }
    function effectLabel(id) {
        return effectsRu[id] || (id?"Эффект без перевода":"Без эффекта")
    }
    function statusLabel(status) {
        return ({"draft":"Черновик","active":"Активен","paused":"На паузе","cancelled":"Отменён",
            "blocked":"Заблокирован","completed":"Завершён","revalidating":"Сверка"})[status] || ""
    }
    onTabChanged: if (scroll) scroll.contentY=0
    Component.onCompleted: overview()
    Connections {
        target: panel
        function onEngineeringResult(ticket, r) {
            if (ticket !== root.pending) return
            root.pending = ""
            if (r.error) {root.error=r.error; root.decision=null; return}
            if (root.action === "overview") {
                const requested = root.initialGoal
                const previous = requested || root.plan.plan_id
                if(requested)root.goalConsumed()
                const shipId = root.ship.ship_id
                if (root.pilot !== r.pilot) root.resetEditor()
                root.materialGroups=r.material_groups || ({});root.pilot = r.pilot; root.engineersRu = r.engineers || ({}); root.blueprintsRu = r.blueprints || ({}); root.effectsRu = r.effects || ({})
                root.fleetKnown = !!r.fleet_known
                root.ships = r.ships || []; root.plans = r.plans || []; root.focusRevision = r.focus_revision
                root.ship = root.ships.find(s=>s.ship_id===shipId) || root.ships.find(s=>s.current) || root.ships[0] || ({})
                const p = root.plans.find(p=>p.plan_id===previous)
                if (previous && !p) root.resetEditor()
                if (p) root.openPlan(p, requested?"Материалы":root.tab, root.slot.slot)
            } else if (root.action === "options") {
                root.options=r
                const planTarget=root.tab==="Инженеры" && root.targets.find(t=>t.slot_id===r.slot_id)
                blueprints.currentIndex=Math.max(0,(r.options || []).findIndex(o=>o.blueprint_id===planTarget?.blueprint_id))
                grade.currentIndex=grade.count-1; effect.currentIndex=0; engineer.currentIndex=0
            } else if (root.action === "preview") root.decision = r
            else if (root.action === "apply") {
                root.decision=null; root.editing=false; root.plan={plan_id:r.plan_id}; root.overview()
            } else if (root.action === "detail") {
                root.detail=r; root.plan=r.plan
                if (r.section==="configuration") root.targets=root.targets.concat(r.targets || [])
                if (r.section==="progress") root.progress=root.progress.concat(r.progress || [])
                if (r.section==="materials") root.materials=root.materials.concat(r.materials || [])
                if (r.next_cursor) root.request("detail",{plan_id:r.plan.plan_id,section:r.section,cursor:r.next_cursor})
                else if (r.section==="configuration") root.request("detail",{plan_id:r.plan.plan_id,section:"progress"})
                else if (r.section==="progress") root.request("detail",{plan_id:r.plan.plan_id,section:"materials"})
                else if (root.tab==="Инженеры") root.showEngineers(root.restoreSlot)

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
        RowLayout {
            Layout.fillWidth:true
            Flow {
                Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:5
                Repeater {
                    model:["Обзор","План","Материалы","Инженеры"]
                    FlightButton {
                        required property string modelData
                        text:modelData; selected:root.tab===modelData
                        enabled:!root.pending
                        onClicked:{if (modelData==="Инженеры") root.showEngineers();else root.tab=modelData}
                    }
                }
            }
            FlightButton {text:"Обновить";glyph:"arrows-clockwise";enabled:!root.pending;onClicked:root.overview()}
        }
        Flickable {
            id:scroll;objectName:"engineeringScroll"
            Layout.fillWidth:true; Layout.fillHeight:true; clip:true; contentWidth:width
            contentHeight:body.implicitHeight+12; boundsBehavior:Flickable.StopAtBounds
            ScrollBar.vertical:MarvinScrollBar {}
            ColumnLayout {
                id:body; width:parent.width-12; spacing:10
                Caption {visible:root.tab==="Обзор" && !root.pending && !root.error && !root.fleetKnown
                    text:"Полный состав флота неизвестен. Откройте верфь в игре и обновите список."}
                Caption {visible:root.tab==="Обзор" && !!root.ship.slots && !root.ship.slots.length
                    text:"Оснащение этого корабля неизвестно. Пересядьте на него в игре и обновите данные."}
                Caption {visible:!!root.error;text:root.error;color:FlightTheme.caution}
                Caption {visible:!!root.pending;text:"Сверка с EDGPT…"}
                Sheet {
                    visible:!!root.decision
                    Heading {text:root.decision?.title || ""}
                    Caption {text:root.decision?.details || ""}
                    RowLayout {
                        FlightButton {text:"Подтвердить";enabled:!root.pending;onClicked:{
                            const d=root.decision
                            root.request("apply",{body:JSON.stringify(root.pendingChange),pilot:root.pilot,
                                key:d.key,proposed_id:d.proposed_id,digest:d.digest,deadline:d.deadline})
                        }}
                        FlightButton {text:"Назад";onClicked:root.decision=null}
                    }
                }
                ColumnLayout {
                    visible:root.tab==="Обзор" && !root.decision
                    Layout.fillWidth:true;spacing:12
                    Rectangle {
                        Layout.fillWidth:true;implicitHeight:shipDeck.implicitHeight+30;radius:8;border.color:FlightTheme.edge
                        gradient:Gradient {orientation:Gradient.Horizontal
                            GradientStop {position:0;color:Qt.tint(FlightTheme.surface,Qt.alpha(FlightTheme.ink,.17))}
                            GradientStop {position:1;color:FlightTheme.well}}
                        GridLayout {
                            id:shipDeck;x:16;y:15;width:parent.width-32;columns:width>680?3:2;columnSpacing:16
                            ShipHologram {Layout.preferredWidth:Math.min(170,shipDeck.width*.23);Layout.preferredHeight:120
                                symbol:root.ship.silhouette || "unknown";model:root.ship.model || ""}
                            ColumnLayout {Layout.fillWidth:true;spacing:3
                                Txt {text:"ИНЖЕНЕРНЫЙ ЦЕНТР";color:FlightTheme.ink;size:12;font.letterSpacing:1.2;strong:true}
                                Txt {text:root.ship.name || "Корабль не наблюдался";size:28;strong:true;Layout.fillWidth:true}
                                Caption {visible:!root.ship.model || root.ship.name!==root.ship.model
                                    text:root.ship.model || "Дождитесь LoadGame и Loadout в Journal."}
                                Txt {text:root.ship.current?"Текущий корабль":root.ship.slots?"Корабль флота":"Корабль вне списка флота";visible:!!root.ship.ship_id;size:13;color:FlightTheme.bright}
                            }
                            ColumnLayout {
                                Layout.columnSpan:shipDeck.columns===2?2:1;Layout.fillWidth:true;Layout.preferredWidth:240;spacing:4
                                Txt {text:"КОРАБЛИ ФЛОТА  ·  "+root.ships.length;color:FlightTheme.bright;size:12;strong:true;font.letterSpacing:.6}
                                Choice {
                                    objectName:"engineeringShipChoice"
                                    Layout.fillWidth:true;Layout.minimumWidth:0
                                    model:root.ships.map(s=>s.label)
                                    displayText:currentIndex>=0 ? currentText : root.ship.label || "Нет кораблей"
                                    currentIndex:root.ships.findIndex(s=>s.ship_id===root.ship.ship_id);onActivated:i=>root.pickShip(i)}
                                FlightButton {text:"Оснащение корабля";glyph:"cube";onClicked:panel.openFlightSectionDetail("ship")}
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true
                        Heading {text:"Инженерные планы"}
                        FlightButton {text:"Создать план";glyph:"note-pencil";enabled:!!root.ship.slots?.length
                            onClicked:{root.resetEditor();root.tab="План";root.editing=true;titleInput.text="";root.pickSlot(0)}}
                    }
                    Caption {visible:!root.plans.length;text:"Создайте первый план для выбранного корабля."}
                    Repeater {
                        model:root.plans
                        Button {
                            id:planRow
                            required property var modelData
                            required property int index
                            readonly property var vessel:root.ships.find(s=>s.ship_id===modelData.ship_id) || modelData.former_ship || ({})
                            objectName:"engineeringPlan_"+index
                            Layout.fillWidth:true;implicitHeight:Math.max(contentItem.implicitHeight+16,64)
                            leftPadding:14;rightPadding:14;topPadding:8;bottomPadding:8;hoverEnabled:true
                            Accessible.name:modelData.title+" · "+root.statusLabel(modelData.status)
                            onClicked:root.openPlan(modelData)
                            background:Rectangle {radius:5;color:planRow.hovered?Qt.tint(FlightTheme.well,Qt.alpha(FlightTheme.ink,.12)):FlightTheme.well
                                border.color:planRow.visualFocus?FlightTheme.ink:FlightTheme.edge
                                Rectangle {width:3;height:parent.height;color:planRow.modelData.status==="active"?FlightTheme.good:FlightTheme.edge}}
                            contentItem:RowLayout {spacing:12
                                Glyph {symbol:planRow.modelData.selected?"push-pin":"list-checks";Layout.preferredWidth:24;Layout.preferredHeight:24;color:FlightTheme.ink}
                                ColumnLayout {Layout.fillWidth:true;spacing:2
                                    Txt {Layout.fillWidth:true;text:planRow.modelData.title;size:18;strong:true}
                                    Txt {Layout.fillWidth:true;text:[planRow.vessel.label,planRow.modelData.selected?"Фокус HUD":""].filter(Boolean).join("  ·  ");size:13;color:FlightTheme.muted}}
                                Txt {text:root.statusLabel(planRow.modelData.status);color:planRow.modelData.status==="active"?FlightTheme.good:FlightTheme.bright;strong:true;size:14}
                                Glyph {symbol:"caret-right";Layout.preferredWidth:16;Layout.preferredHeight:16;color:FlightTheme.bright}
                            }
                        }
                    }
                    Heading {text:"Инженерия на борту";visible:fitted.count>0}
                    GridLayout {
                        Layout.fillWidth:true;columns:width>730?2:1;columnSpacing:8;rowSpacing:6
                        Repeater {
                            id:fitted;model:(root.ship.slots || []).filter(s=>s.blueprint_id)
                            Sheet {
                                required property var modelData
                                Layout.preferredWidth:360
                                RowLayout {
                                    Layout.fillWidth:true;spacing:8
                                    Glyph {symbol:modelData.group==="weapon"?"crosshair":"cube";color:FlightTheme.ink;Layout.preferredWidth:21;Layout.preferredHeight:21}
                                    ColumnLayout {Layout.fillWidth:true;spacing:1
                                        Txt {Layout.fillWidth:true;text:modelData.title+" "+(modelData.rating || "");strong:true;size:16}
                                        Caption {text:root.blueprintLabel(modelData.blueprint_id)+(modelData.level?" · G"+modelData.level:"")}}
                                    FlightButton {glyph:"user";hint:"Инженеры этого модуля";enabled:!root.pending
                                        onClicked:{root.showEngineers(modelData.slot)}}
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    visible:root.tab==="План" && !root.decision
                    Layout.fillWidth:true
                    Caption {visible:!root.selectedPlan && !root.editing;text:"Выберите план на вкладке «Обзор» или создайте новый."}
                    Sheet {
                        visible:root.editing
                        Heading {text:root.selectedPlan?"Редактирование целей":"Новый план"}
                        TextField {id:titleInput;visible:!root.selectedPlan;Layout.fillWidth:true;maximumLength:100;placeholderText:"Название плана"}
                        RowLayout {visible:!root.selectedPlan;Caption {text:"Приоритет"} SpinBox {id:priority;from:0;to:100}}
                        Choice {Layout.fillWidth:true;model:(root.ship.slots || []).map(s=>s.title+" "+(s.rating||"")+" · "+s.slot_label)
                            currentIndex:(root.ship.slots || []).findIndex(s=>s.slot===root.slot.slot);onActivated:i=>root.pickSlot(i)}
                        Caption {visible:!!root.options.reason;text:root.options.reason || ""}
                        Choice {id:blueprints;visible:count>0;Layout.fillWidth:true;model:(root.options.options || []).map(o=>o.name)}
                        RowLayout {
                            visible:!!root.choice.blueprint_id;Layout.fillWidth:true
                            Choice {id:grade;model:(root.choice.grades || []).map(g=>"G"+g);implicitWidth:80}
                            Choice {id:effect;Layout.fillWidth:true;model:["Сохранить эффект","Без эффекта"].concat(root.effects.map(root.effectLabel))}
                        }
                        Choice {id:engineer;visible:!!root.choice.blueprint_id;Layout.fillWidth:true
                            model:["Подобрать инженера"].concat(root.engineerList.map(e=>root.engineerLabel(e.name)+" · подтверждён G"+e.max_grade))}
                        FlightButton {text:"Добавить цель слота";enabled:!!root.choice.blueprint_id && !root.pending;onClicked:root.addTarget()}
                    }
                    EngineeringPlanView {Layout.fillWidth:true;editor:root;visible:root.selectedPlan || root.targets.length>0}
                    Flow {
                        Layout.fillWidth:true;Layout.preferredHeight:childrenRect.height;spacing:6
                        FlightButton {visible:root.editing;text:"Проверить изменения";enabled:!!root.targets.length && (root.selectedPlan || !!titleInput.text.trim());onClicked:root.save()}
                        FlightButton {objectName:"editEngineeringTargets";visible:!root.editing && root.selectedPlan && !["completed","cancelled"].includes(root.plan.status);text:"Изменить цели";onClicked:{root.editing=true;root.pickSlot(0)}}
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
                EngineeringMaterials {Layout.fillWidth:true;editor:root;visible:root.tab==="Материалы" && !root.decision}
                EngineeringEngineers {Layout.fillWidth:true;editor:root;visible:root.tab==="Инженеры" && !root.decision}
            }
        }
    }
}
