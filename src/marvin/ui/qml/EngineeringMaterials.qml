import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: view
    required property var editor
    readonly property var detail: editor.detail
    readonly property bool known: detail.exact===true && typeof detail.deficit==="number"
    readonly property bool filtered: editor.missingOnly && editor.materials.length>0 &&
        !editor.materials.some(m=>m.deficit===null || m.deficit>0)
    readonly property int covered: known ? detail.needed-detail.deficit : 0
    readonly property real fraction: known && detail.needed>0 ? covered/detail.needed : 0
    readonly property int amountWidth: width<710 ? 53 : Math.min(87,width*.09)
    readonly property var measures: [
        ["needed","Нужно"],["stock","Запас"],["other_reserve","Чужой резерв"],["available","Доступно"],["deficit","Дефицит"]]
    readonly property var groups: [["Manufactured","Произведённые","gear-six"],["Raw","Сырьё","cube"],["Encoded","Данные","circuitry"]]
    readonly property var icons: ({MECHANICAL_COMPONENTS:"gear-six", CAPACITORS:"lightning", CONDUCTIVE:"circuitry",
        CHEMICAL:"thermometer", SHIELDING:"shield", HEAT:"thermometer", THERMIC:"thermometer", ALLOYS:"stack",
        COMPOSITE:"squares-four", CRYSTALS:"cube", SHIELD_DATA:"shield-check", DATA_ARCHIVES:"archive",
        ENCRYPTION_FILES:"key", WAKE_SCANS:"pulse", EMISSION_DATA:"pulse", ENCODED_FIRMWARE:"cpu"})
    spacing:10

    function rowsFor(category) {
        return editor.materials.filter(r=>r.category===category && (!editor.missingOnly || r.deficit===null || r.deficit>0))
            .sort((a,b)=>(b.deficit || 0)-(a.deficit || 0) || a.name.localeCompare(b.name,"ru"))
    }
    function count(n) { return typeof n==="number"?String(n):"—" }
    component Label: Txt {size:12;strong:true;font.letterSpacing:0.6;color:FlightTheme.muted}
    component Numeric: Txt {
        Layout.preferredWidth:view.amountWidth;Layout.minimumWidth:view.amountWidth
        horizontalAlignment:Text.AlignHCenter;font.family:FlightTheme.digits
    }

    Rectangle {
        Layout.fillWidth:true;implicitHeight:summary.implicitHeight+26;radius:8;border.color:FlightTheme.edge
        gradient:Gradient {orientation:Gradient.Horizontal
            GradientStop {position:0;color:Qt.tint(FlightTheme.surface,Qt.alpha(FlightTheme.ink,.15))}
            GradientStop {position:1;color:FlightTheme.well}}
        GridLayout {
            id:summary;x:16;y:13;width:parent.width-32;columns:view.width<590?1:2;rowSpacing:8;columnSpacing:28
            ColumnLayout {
                Layout.fillWidth:true;spacing:3
                Label {text:"СНАБЖЕНИЕ КОРАБЛЯ";color:FlightTheme.ink}
                Txt {Layout.fillWidth:true;text:editor.plan.title || "Материалы плана";size:26;strong:true}
                Txt {Layout.fillWidth:true;size:14;color:FlightTheme.bright;text:editor.selectedPlan?
                    [editor.ship.name,editor.satisfied ? "Цели достигнуты" : view.known ? view.covered+" из "+view.detail.needed+" ед. обеспечено" :
                        view.detail.needed==null ? "Стоимость неизвестна" : view.detail.exact ? "Запас неизвестен" : "Частичный расчёт"].filter(Boolean).join("  ·  "):
                    "Выберите план на вкладке «Обзор»."}
            }
            RowLayout {
                Layout.fillWidth:true;spacing:20
                ColumnLayout {
                    Layout.fillWidth:true;spacing:4
                    Label {text:view.known && !editor.satisfied?"ОБЕСПЕЧЕНО":"НУЖНО"}
                    Txt {text:view.known && view.detail.needed>0 ? Math.round(view.fraction*100)+" %" : editor.demand;size:view.known?26:18;strong:true;color:FlightTheme.bright}
                    Rectangle {Layout.fillWidth:true;implicitHeight:5;radius:2;color:FlightTheme.edge
                        Rectangle {width:parent.width*view.fraction;height:parent.height;radius:2;color:FlightTheme.good}}
                }
                Rectangle {Layout.preferredWidth:1;Layout.fillHeight:true;color:FlightTheme.edge}
                ColumnLayout {
                    Layout.preferredWidth:view.width<710?109:146;spacing:2
                    Label {text:"НЕ ХВАТАЕТ";color:FlightTheme.bright}
                    Txt {objectName:"engineeringTotalDeficit";text:editor.shortage
                        color:view.known && view.detail.deficit>0?FlightTheme.caution:FlightTheme.paper;size:view.known?28:17;strong:true}
                }
            }
        }
    }
    Txt {
        objectName:"engineeringMaterialStatus"
        Layout.fillWidth:true;size:15;strong:true
        visible:editor.selectedPlan && !editor.pending && !!text
        color:editor.satisfied && editor.plan.status!=="cancelled" ? FlightTheme.good : FlightTheme.bright
        text:editor.plan.status==="cancelled" ? "План отменён. Резерв освобождён. Для новых улучшений создайте план." :
            editor.satisfied ? "Оснащение подтверждено. Материалы больше не нужны." :
            !view.known ? (view.detail.next_action || "") +
                (editor.materials.length && !view.detail.exact ? ". В таблице только известная часть расходов." : "") :
            view.detail.deficit===0 ? "Материалов хватает для всех целей плана." : ""
    }
    RowLayout {
        Layout.fillWidth:true;visible:editor.selectedPlan && editor.materials.length>0
        Txt {text:"Ведомость материалов";strong:true;size:20;Layout.fillWidth:true}
        FlightButton {objectName:"engineeringShortageFilter";text:"Только дефицит";glyph:"warning";selected:editor.missingOnly
            onClicked:editor.missingOnly=!editor.missingOnly}
    }
    RowLayout {
        visible:editor.materials.length>0 && !view.filtered;Layout.fillWidth:true;Layout.leftMargin:12;Layout.rightMargin:12;spacing:3
        Label {text:"МАТЕРИАЛ / КЛАСС";Layout.fillWidth:true}
        Repeater {model:view.measures
            Numeric {required property var modelData;text:modelData[1];size:12;strong:true;color:FlightTheme.muted}}
    }
    Repeater {
        model:view.groups
        ColumnLayout {
            id:section
            required property var modelData
            readonly property var entries:view.rowsFor(modelData[0])
            visible:entries.length>0;Layout.fillWidth:true;spacing:2
            RowLayout {
                Layout.fillWidth:true;spacing:8;Layout.topMargin:3;Layout.bottomMargin:2
                Glyph {symbol:section.modelData[2];color:FlightTheme.ink;Layout.preferredWidth:18;Layout.preferredHeight:18}
                Label {text:section.modelData[1].toUpperCase();color:FlightTheme.bright}
                Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
            }
            Repeater {
                model:section.entries
                ColumnLayout {
                    id:line
                    required property var modelData
                    readonly property bool missing:typeof modelData.deficit==="number" && modelData.deficit>0
                    readonly property bool expanded:editor.materialInfo===modelData.material_id
                    Layout.fillWidth:true;spacing:0
                    Button {
                        id:rowButton
                        objectName:"engineeringMaterial_"+line.modelData.material_id
                        Layout.fillWidth:true;implicitHeight:Math.max(38,contentItem.implicitHeight+8)
                        leftPadding:12;rightPadding:12;topPadding:4;bottomPadding:4;hoverEnabled:true
                        Accessible.name:line.modelData.name+" G"+line.modelData.grade+". "+view.measures.map(
                            m=>m[1]+" "+view.count(line.modelData[m[0]])).join(", ")+". Способы получения"
                        Accessible.description:line.expanded?"Сведения раскрыты":"Показать способы получения"
                        onClicked:editor.materialInfo=line.expanded?"":line.modelData.material_id
                        background:Rectangle {
                            color:line.missing?Qt.tint(FlightTheme.well,Qt.alpha(FlightTheme.caution,.10)):
                                rowButton.hovered || line.expanded?Qt.tint(FlightTheme.well,Qt.alpha(FlightTheme.ink,.12)):FlightTheme.well
                            border.width:rowButton.visualFocus?2:0;border.color:FlightTheme.ink;radius:3
                            Rectangle {width:3;height:parent.height;visible:line.missing;color:FlightTheme.caution}
                        }
                        contentItem:RowLayout {
                            spacing:3
                            RowLayout {
                                Layout.fillWidth:true;spacing:7
                                Glyph {symbol:line.expanded?"caret-down":"caret-right";Layout.preferredWidth:12;Layout.preferredHeight:12;color:FlightTheme.muted}
                                Glyph {symbol:view.icons[editor.materialGroups[line.modelData.material_id]] || section.modelData[2];Layout.preferredWidth:16;Layout.preferredHeight:16;color:line.missing?FlightTheme.caution:FlightTheme.ink}
                                Txt {text:line.modelData.name;Layout.fillWidth:true;size:14;strong:line.missing;color:FlightTheme.paper}
                                ColumnLayout {
                                    spacing:2;Layout.rightMargin:6
                                    Label {text:"G"+line.modelData.grade;color:FlightTheme.bright}
                                    Row {spacing:1
                                        Repeater {model:5
                                            Rectangle {required property int index;width:3;height:3;color:index<line.modelData.grade?FlightTheme.ink:FlightTheme.edge}}}
                                }
                            }
                            Repeater {
                                model:view.measures
                                Numeric {required property var modelData
                                    objectName:"engineeringBalance_"+line.modelData.material_id+"_"+modelData[0]
                                    text:view.count(line.modelData[modelData[0]]);size:16
                                    strong:modelData[0]==="deficit" || modelData[0]==="needed"
                                    color:modelData[0]==="deficit" && line.missing?FlightTheme.caution:
                                        modelData[0]==="other_reserve" && line.modelData.other_reserve>0?FlightTheme.bright:FlightTheme.paper}
                            }
                        }
                    }
                    ColumnLayout {
                        visible:line.expanded;Layout.fillWidth:true;Layout.leftMargin:32;Layout.rightMargin:12;Layout.topMargin:5;Layout.bottomMargin:8;spacing:4
                        Label {text:"СПОСОБЫ ПОЛУЧЕНИЯ  ·  ЛИМИТ "+line.modelData.inventory_limit+" ЕД.";color:FlightTheme.bright}
                        Txt {Layout.fillWidth:true;text:line.modelData.gathering || "Способ получения неизвестен";size:14}
                        Txt {Layout.fillWidth:true;text:line.modelData.exchange || "";visible:!!text;size:13;color:FlightTheme.muted}
                    }
                }
            }
        }
    }
    FlightButton {visible:editor.selectedPlan && !editor.pending && !editor.materials.length
        text:"Посмотреть цели";glyph:"flag";onClicked:editor.tab="План"}
    Txt {visible:editor.selectedPlan && view.filtered
        text:"Фильтр не нашёл дефицита. Снимите его, чтобы увидеть всю ведомость.";color:FlightTheme.muted;Layout.fillWidth:true}
}
