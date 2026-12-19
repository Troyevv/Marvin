import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: view
    required property var editor
    readonly property var detail: editor.detail
    readonly property var ship: editor.ship
    readonly property var stock: editor.materials
    readonly property var targets: editor.targets
    readonly property var progress: editor.progress
    readonly property bool confirmed: detail.exact === true && typeof detail.deficit === "number"
    readonly property int covered: confirmed ? detail.needed-detail.deficit : 0
    readonly property var missing: stock.filter(r=>r.deficit>0)
    readonly property real fraction: confirmed && detail.needed ? covered/detail.needed : 0
    readonly property bool compact: width < 805
    property bool showAllMetrics: false
    readonly property var comparison: progress.slice().sort((a,b)=>(b.slot_id==="FrameShiftDrive")-(a.slot_id==="FrameShiftDrive"))
        .reduce((rows,p)=>rows.concat((p.comparison || []).map(r=>Object.assign({},r,{module:moduleName(moduleFor(p.slot_id),p.slot_id)}))),[])
    readonly property var engineers: progress.map(p=>p.engineer?.name).filter((n,i,a)=>n && a.indexOf(n)===i)
    spacing:12

    function qty(n,digits) {
        return typeof n === "number" ? n.toLocaleString(Qt.locale("ru_RU"),"f",digits) : "—"
    }
    function signed(n,digits) {return (n>0?"+":"")+qty(n,digits)}
    function moduleFor(id) { return (ship.slots || []).find(s=>s.slot===id) || ({}) }
    function moduleName(mod,id) {
        if (mod.slot==="FrameShiftDrive" && mod.symbol?.indexOf("_overcharge_")>=0) return "РСД с форсажем"
        return mod.title || id
    }
    function icon(slot,group) {
        if(slot==="MainEngines")return "rocket-launch"
        if(slot==="FrameShiftDrive")return "planet"
        if(slot==="PowerPlant" || slot==="PowerDistributor")return "lightning"
        return ({"weapon":"crosshair","utility":"gear-six","core":"circuitry","internal":"cube"})[group] || "gear-six"
    }
    component Label: Txt {size:12;font.letterSpacing:1.05;strong:true;color:FlightTheme.muted}
    component Rule: Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
    component Well: Rectangle {
        id:well
        default property alias interior: inset.data
        property int padding:15
        color:FlightTheme.well;border.color:FlightTheme.edge;radius:8
        implicitHeight:inset.implicitHeight+2*padding;Layout.fillWidth:true
        ColumnLayout {id:inset;x:well.padding;y:well.padding;width:well.width-2*well.padding;spacing:9}
    }
    component Stat: ColumnLayout {
        required property string label
        required property string value
        property color ink:FlightTheme.paper
        Layout.fillWidth:true;spacing:3
        Label {text:parent.label;Layout.fillWidth:true}
        Txt {text:parent.value;size:22;strong:true;color:parent.ink;font.family:FlightTheme.digits}
    }

    Rectangle {
        id:hero
        Layout.fillWidth:true;implicitHeight:heroContent.implicitHeight+26;radius:8
        border.color:FlightTheme.edge
        gradient:Gradient {
            orientation:Gradient.Horizontal
            GradientStop {position:0;color:Qt.tint(FlightTheme.surface,Qt.alpha(FlightTheme.ink,.13))}
            GradientStop {position:1;color:FlightTheme.well}
        }
        GridLayout {
            id:heroContent;x:15;y:13;width:hero.width-30;columns:view.compact?1:2;columnSpacing:24;rowSpacing:10
            RowLayout {
                Layout.fillWidth:true;spacing:14
                ShipHologram {Layout.preferredWidth:view.width<550?62:93;Layout.preferredHeight:view.width<550?62:86
                    symbol:view.ship.silhouette || "unknown";model:view.ship.model || ""}
                ColumnLayout {
                    Layout.fillWidth:true;spacing:2
                    Label {text:"ИНЖЕНЕРНЫЙ ПЛАН";color:FlightTheme.ink}
                    Txt {text:editor.plan.title || "Новый план";size:28;strong:true;Layout.fillWidth:true}
                    Txt {text:(view.ship.model || "")+(view.ship.name && view.ship.name!==view.ship.model?" «"+view.ship.name+"»":"")+
                        (editor.plan.status?"  ·  "+editor.statusLabel(editor.plan.status):"");size:14;color:FlightTheme.bright;Layout.fillWidth:true}
                }
            }
            ColumnLayout {
                Layout.fillWidth:true;Layout.preferredWidth:360;spacing:8
                RowLayout {
                    Layout.fillWidth:true;spacing:15
                    Stat {label:"ЦЕЛИ";value:qsTr("%1 мод.").arg(view.targets.length)}
                    Stat {label:"МАТЕРИАЛЫ";value:view.confirmed?view.covered+" / "+view.detail.needed:editor.demand}
                    Stat {label:"ДЕФИЦИТ";value:editor.shortage
                        ink:!view.confirmed || view.missing.length?FlightTheme.caution:FlightTheme.good}
                }
                Rectangle {Layout.fillWidth:true;implicitHeight:5;radius:2;color:FlightTheme.edge
                    Rectangle {width:parent.width*view.fraction;height:parent.height;radius:2;color:FlightTheme.good}}
                Txt {text:editor.satisfied?"Целевое оснащение подтверждено":view.confirmed?"Обеспеченность материалами  ·  "+view.qty(view.fraction*100,0)+" %":"Обеспеченность материалами уточняется"
                    size:12;color:FlightTheme.muted}
            }
        }
    }

    GridLayout {
        Layout.fillWidth:true;columns:view.compact?1:2;columnSpacing:14;rowSpacing:12
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:560;Layout.alignment:Qt.AlignTop;spacing:9
            Label {text:"ЦЕЛЕВЫЕ МОДУЛИ";color:FlightTheme.bright}
            Repeater {
                model:view.targets
                Well {
                    id:moduleCard
                    required property var modelData
                    readonly property var mod:view.moduleFor(modelData.slot_id)
                    readonly property var evidence:view.progress.find(p=>p.slot_id===modelData.slot_id) || ({})
                    readonly property int current:(evidence.current_blueprint || mod.blueprint_id || "").toLowerCase()===
                        modelData.blueprint_id.toLowerCase() ? evidence.current_grade || mod.level || 0 : 0
                    readonly property var shortages:view.missing.filter(m=>(evidence.ingredients || {})[m.material_id]>0)
                    RowLayout {
                        Layout.fillWidth:true;spacing:10
                        Rectangle {
                            implicitWidth:42;implicitHeight:42;radius:9
                            color:Qt.alpha(FlightTheme.ink,.10)
                            Glyph {anchors.centerIn:parent;width:28;height:28;color:FlightTheme.ink;symbol:view.icon(moduleCard.mod.slot,moduleCard.mod.group)}
                        }
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:1
                            Txt {Layout.fillWidth:true;text:view.moduleName(moduleCard.mod,moduleCard.modelData.slot_id)+" "+(moduleCard.mod.rating || "")
                                size:21;strong:true;color:FlightTheme.paper}
                            Txt {Layout.fillWidth:true;text:editor.blueprintLabel(moduleCard.modelData.blueprint_id)+"  ·  "+
                                editor.engineerLabel(moduleCard.evidence.engineer?.name || moduleCard.modelData.engineer)
                                size:13;color:FlightTheme.muted}
                        }
                        FlightButton {glyph:"user";hint:"Инженеры этого модуля";enabled:!editor.pending
                            onClicked:editor.showEngineers(moduleCard.modelData.slot_id)}
                    }
                    RowLayout {
                        Layout.fillWidth:true;spacing:4
                        Repeater {
                            model:5
                            Rectangle {
                                id:stage
                                required property int index
                                readonly property bool goal:index+1===moduleCard.modelData.grade && !moduleCard.evidence.grade_complete
                                readonly property bool fitted:index+1===moduleCard.current
                                readonly property bool complete:index+1<moduleCard.current || (fitted && moduleCard.evidence.grade_complete===true)
                                Layout.fillWidth:true;implicitHeight:37;radius:4
                                color:goal?Qt.alpha(FlightTheme.ink,.17):fitted?Qt.alpha(FlightTheme.good,.20):complete?Qt.alpha(FlightTheme.good,.08):FlightTheme.surface
                                border.color:goal?FlightTheme.ink:fitted?FlightTheme.good:FlightTheme.edge
                                Row {
                                    anchors.centerIn:parent;spacing:5
                                    Glyph {visible:stage.goal || stage.complete || stage.fitted;width:13;height:13;anchors.verticalCenter:parent.verticalCenter
                                        symbol:stage.goal?"flag":stage.complete?"check":"gauge";color:stage.goal?FlightTheme.ink:FlightTheme.good}
                                    Txt {text:"G"+(stage.index+1);size:14;strong:stage.goal || stage.fitted;color:stage.goal?FlightTheme.bright:stage.fitted || stage.complete?FlightTheme.good:FlightTheme.muted}
                                }
                                Rectangle {visible:stage.goal || stage.fitted;anchors.bottom:parent.bottom;width:parent.width;height:3;radius:2;color:stage.goal?FlightTheme.ink:FlightTheme.good}
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        ColumnLayout {Layout.fillWidth:true;spacing:1
                            Label {text:"УСТАНОВЛЕНО"}
                            Txt {Layout.fillWidth:true;text:moduleCard.evidence.effect_complete===null ? "Эффект не подтверждён" :
                                editor.effectLabel(moduleCard.evidence.current_effect || moduleCard.mod.effect_id);size:14}}
                        Glyph {symbol:"caret-right";width:13;height:13;color:FlightTheme.muted}
                        ColumnLayout {Layout.fillWidth:true;spacing:1
                            Label {text:"ЦЕЛЬ";color:FlightTheme.ink}
                            Txt {Layout.fillWidth:true;text:editor.effectLabel("experimental_effect_id" in moduleCard.modelData?
                                moduleCard.modelData.experimental_effect_id:moduleCard.mod.effect_id);size:15;strong:true;color:FlightTheme.bright}}
                    }
                    Txt {visible:!!text;Layout.fillWidth:true;size:14;strong:true
                        color:moduleCard.evidence.complete ? FlightTheme.good : FlightTheme.bright
                        text:moduleCard.evidence.complete ? "Цель подтверждена" :
                            moduleCard.evidence.grade_complete ? "Уровень подтверждён" :
                            moduleCard.current ? "Качество G"+moduleCard.current+" · "+
                                (typeof moduleCard.evidence.current_quality==="number" ?
                                Math.floor(100*moduleCard.evidence.current_quality)+" %" : "неизвестно") : ""}
                    Txt {visible:!!moduleCard.evidence.reasons?.length || !!moduleCard.shortages.length;Layout.fillWidth:true;size:13;color:FlightTheme.caution
                        text:moduleCard.evidence.reasons?.length?moduleCard.evidence.reasons.join(" · "):
                            moduleCard.shortages.map(m=>m.name+"  −"+m.deficit).join("   ·   ")}
                    FlightButton {visible:editor.editing;text:"Убрать цель";onClicked:editor.targets=editor.targets.filter(t=>t.slot_id!==moduleCard.modelData.slot_id)}
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:390;Layout.alignment:Qt.AlignTop;spacing:9
            Label {text:"РАСЧЁТ ПО МОДЕЛИ";color:FlightTheme.bright}
            Well {
                HeadingText {text:"Изменение характеристик"}
                Repeater {
                    model:view.showAllMetrics?view.comparison:view.comparison.slice(0,2)
                    ColumnLayout {
                        id:metric
                        required property var modelData
                        readonly property real diff:modelData.after-modelData.before
                        readonly property int digits:Number.isInteger(modelData.before)&&Number.isInteger(modelData.after)?0:2
                        readonly property real scale:Math.max(modelData.before,modelData.after)
                        Layout.fillWidth:true;spacing:4
                        Rule {}
                        RowLayout {
                            Layout.fillWidth:true
                            Txt {Layout.fillWidth:true;text:metric.modelData.label+(view.showAllMetrics?" · "+metric.modelData.module:"");size:14;strong:true}
                            Txt {text:view.signed(metric.diff,metric.digits)+" "+metric.modelData.unit+
                                (metric.modelData.before?"  ("+view.signed(100*metric.diff/metric.modelData.before,1)+" %)":"")
                                size:14;strong:true;color:metric.modelData.label==="Оптимальная масса"?FlightTheme.good:FlightTheme.bright}
                        }
                        Repeater {
                            model:[["Сейчас",metric.modelData.before],["Цель",metric.modelData.after]]
                            RowLayout {
                                required property var modelData
                                required property int index
                                Layout.fillWidth:true;spacing:7
                                Txt {text:parent.modelData[0];Layout.preferredWidth:45;size:12;color:FlightTheme.muted}
                                Rectangle {Layout.fillWidth:true;implicitHeight:5;color:Qt.alpha(FlightTheme.ink,.10);radius:2
                                    Rectangle {width:metric.scale>0?parent.width*modelData[1]/metric.scale:0;height:parent.height;radius:2;color:index?FlightTheme.ink:FlightTheme.muted}}
                                Txt {text:view.qty(parent.modelData[1],metric.digits)+" "+metric.modelData.unit;size:14;strong:parent.index===1}
                            }
                        }
                    }
                }
                FlightButton {visible:view.comparison.length>2;text:view.showAllMetrics?"Свернуть характеристики":"Все характеристики ("+view.comparison.length+")"
                    onClicked:view.showAllMetrics=!view.showAllMetrics}
                Txt {visible:!view.comparison.length;text:"Для выбранной конфигурации прогноз ещё не подтверждён.";Layout.fillWidth:true;size:14;color:FlightTheme.muted}
            }
            Well {
                readonly property bool shortage:view.missing.length>0
                border.color:shortage?FlightTheme.caution:FlightTheme.edge
                color:Qt.tint(FlightTheme.well,Qt.alpha(shortage?FlightTheme.caution:FlightTheme.ink,.07))
                RowLayout {
                    Glyph {symbol:"flag";color:FlightTheme.caution;Layout.preferredWidth:21;Layout.preferredHeight:21}
                    Label {text:"СЛЕДУЮЩЕЕ ДЕЙСТВИЕ";color:FlightTheme.bright}
                }
                HeadingText {text:view.detail.next_action || "Выберите цель слота"}
                Txt {visible:view.missing.length>0;Layout.fillWidth:true;text:view.missing.map(m=>m.name+"  ×"+m.deficit).join("\n");size:14;color:FlightTheme.caution}
                FlightButton {text:"Проверить материалы";glyph:"stack";onClicked:{editor.missingOnly=view.missing.length>0;editor.tab="Материалы"}}
            }
        }
    }
    component HeadingText: Txt {Layout.fillWidth:true;size:20;strong:true;color:FlightTheme.paper}
}
