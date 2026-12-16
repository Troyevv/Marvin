import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id:view
    required property var editor
    property string selectedName:""
    readonly property var target:editor.targets.find(t=>t.slot_id===editor.slot.slot && t.blueprint_id===editor.choice.blueprint_id)
    readonly property var evidence:editor.progress.find(p=>p.slot_id===editor.slot.slot)
    readonly property string recommended: editor.selectedPlan && !editor.editing && target && evidence && !evidence.reasons.length && !target.engineer &&
        evidence.engineer?.access==="Unlocked" && available(evidence.engineer)>=target.grade ? evidence.engineer.name : ""
    readonly property var roster:editor.engineerList.slice().sort((a,b)=>
        (b.name===recommended)-(a.name===recommended) || accessOrder(a.access)-accessOrder(b.access) ||
        (available(b) || 0)-(available(a) || 0) || b.max_grade-a.max_grade || a.display_name.localeCompare(b.display_name,"ru"))
    readonly property var person:roster.find(e=>e.name===selectedName) || roster[0] || ({})
    readonly property bool single:width<715
    spacing:12

    function available(e) {return e.access==="Unlocked" && Number.isInteger(e.rank) && e.rank>=1 && e.rank<=5 ? Math.min(e.max_grade,e.rank) : null}
    function accessOrder(a) { return a==="Unlocked"?0:a==="Invited"?1:a==="Known"?2:3 }
    function accessInk(a) {return a==="Unlocked"?FlightTheme.good:a==="Invited"?FlightTheme.caution:FlightTheme.muted}
    function dossier(text) {
        if (!text) return []
        const parts=text.match(/^Узнать об инженере:\s*([\s\S]*?)\s*Получить доступ:\s*([\s\S]*?)\s*Первоначальный контракт:\s*([\s\S]*)$/i)
        return parts?[["eye","Знакомство",parts[1]],["key","Приглашение",parts[2]],["shield-check","Разблокировка",parts[3]]]:
            [["info","Условия доступа",text]]
    }
    component Label: Txt {size:12;strong:true;font.letterSpacing:.6;color:FlightTheme.muted}
    component Portrait: Rectangle {
        required property string personName
        color:FlightTheme.surface;clip:true;border.color:FlightTheme.edge
        Image {id:photo;anchors.fill:parent;anchors.margins:1;fillMode:Image.PreserveAspectCrop;mipmap:true
            source:parent.personName?"engineers/"+parent.personName.toLowerCase().replace(/[^a-z0-9]+/g,"_").replace(/_$/,"")+".jpg":""}
        Glyph {visible:photo.status!==Image.Ready;anchors.centerIn:parent;width:30;height:30;symbol:"user";color:FlightTheme.muted}
    }
    RowLayout {
        Layout.fillWidth:true
        ColumnLayout {
            Layout.fillWidth:true;spacing:2
            Label {text:"МАСТЕРСКИЕ";color:FlightTheme.ink}
            Txt {text:"Инженеры модуля";size:26;strong:true;Layout.fillWidth:true}
        }
        Label {text:view.roster.length?"ОТКРЫТО  "+view.roster.filter(e=>e.access==="Unlocked").length+" / "+view.roster.length:"";color:FlightTheme.bright}
    }
    GridLayout {
        Layout.fillWidth:true;columns:view.single?1:2;columnSpacing:12;rowSpacing:5
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:470;spacing:4
            Label {text:"ОБОРУДОВАНИЕ"}
            Choice {Layout.fillWidth:true;Layout.minimumWidth:0
                model:(editor.ship.slots || []).map(s=>s.title+" "+(s.rating || "")+" · "+s.slot_label)
                currentIndex:(editor.ship.slots || []).findIndex(s=>s.slot===editor.slot.slot)
                onActivated:i=>{view.selectedName="";editor.pickSlot(i)}}
        }
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:330;spacing:4
            Label {text:"ЧЕРТЁЖ"}
            Choice {Layout.fillWidth:true;Layout.minimumWidth:0;model:(editor.options.options || []).map(o=>o.name)
                currentIndex:editor.blueprintIndex;onActivated:i=>{view.selectedName="";editor.chooseBlueprint(i)}}
        }
    }
    Txt {visible:!view.roster.length;Layout.fillWidth:true;text:editor.options.reason || "Выберите наблюдавшийся слот для подбора инженера.";color:FlightTheme.muted}
    GridLayout {
        visible:view.roster.length>0;Layout.fillWidth:true;columns:view.single?1:2;columnSpacing:12;rowSpacing:10
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:345;Layout.alignment:Qt.AlignTop;spacing:5
            Label {text:"СПЕЦИАЛИСТЫ";Layout.bottomMargin:2}
            Repeater {
                model:view.roster
                Button {
                    id:card
                    required property var modelData
                    readonly property bool current:view.person.name===modelData.name
                    objectName:"engineeringEngineer_"+modelData.name
                    Layout.fillWidth:true;implicitHeight:Math.max(69,contentItem.implicitHeight+12)
                    leftPadding:8;rightPadding:9;topPadding:6;bottomPadding:6;hoverEnabled:true
                    Accessible.name:modelData.display_name+" · "+editor.accessLabel(modelData.access)+" · максимум G"+modelData.max_grade
                    onClicked:view.selectedName=modelData.name
                    background:Rectangle {radius:5;color:card.current || card.hovered?Qt.tint(FlightTheme.well,Qt.alpha(FlightTheme.ink,.14)):FlightTheme.well
                        border.color:card.current || card.visualFocus?FlightTheme.ink:FlightTheme.edge;border.width:card.visualFocus?2:1
                        Rectangle {width:3;height:parent.height;visible:card.current;color:FlightTheme.ink}}
                    contentItem:RowLayout {
                        spacing:9
                        Portrait {Layout.preferredWidth:62;Layout.preferredHeight:56;personName:card.modelData.name}
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:2
                            Txt {Layout.fillWidth:true;text:card.modelData.display_name;size:16;strong:true}
                            Txt {Layout.fillWidth:true;text:[card.modelData.system,card.modelData.base].filter(Boolean).join(" · ");size:12;color:FlightTheme.bright}
                            Txt {Layout.fillWidth:true;text:editor.accessLabel(card.modelData.access);size:12;color:view.accessInk(card.modelData.access)}
                        }
                        ColumnLayout {spacing:3
                            Label {text:"G"+card.modelData.max_grade;color:FlightTheme.paper}
                            Glyph {visible:card.modelData.name===view.recommended;symbol:"check-circle";color:FlightTheme.good;Layout.preferredWidth:16;Layout.preferredHeight:16}
                        }
                    }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth:true;Layout.preferredWidth:565;Layout.alignment:Qt.AlignTop;spacing:7
            Label {text:view.person.name && view.person.name===view.recommended?"ПОДХОДИТ ДЛЯ ЦЕЛИ ПЛАНА":"ДОСЬЕ ИНЖЕНЕРА";
                color:view.person.name===view.recommended?FlightTheme.good:FlightTheme.muted;Layout.bottomMargin:2}
            Rectangle {
                Layout.fillWidth:true;radius:7;border.color:FlightTheme.edge;color:FlightTheme.well
                implicitHeight:dossierBody.implicitHeight+24
                ColumnLayout {
                    id:dossierBody;x:12;y:12;width:parent.width-24;spacing:10
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        Portrait {Layout.preferredWidth:view.width<865?96:128;Layout.preferredHeight:98;personName:view.person.name || ""}
                        ColumnLayout {
                            Layout.fillWidth:true;spacing:4
                            Txt {Layout.fillWidth:true;text:view.person.display_name || "";size:23;strong:true}
                            Txt {Layout.fillWidth:true;text:[view.person.system,view.person.base].filter(Boolean).join("  /  ");color:FlightTheme.bright;size:14}
                            RowLayout {
                                Glyph {symbol:view.person.access==="Unlocked"?"check-circle":"lock-simple";Layout.preferredWidth:16;Layout.preferredHeight:16;color:view.accessInk(view.person.access)}
                                Txt {text:editor.accessLabel(view.person.access);color:view.accessInk(view.person.access);strong:true;size:13}
                            }
                        }
                    }
                    Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        Repeater {
                            model:[["Предел чертежа",view.person.max_grade ? "G"+view.person.max_grade:"—"],
                                   ["Доступно вам",view.available(view.person)?"G"+view.available(view.person):view.person.access==="Invited" || view.person.access==="Known"?"Закрыто":"Неизвестно"]]
                            ColumnLayout {required property var modelData;required property int index;Layout.fillWidth:true;spacing:2
                                Label {text:modelData[0].toUpperCase()}
                                Txt {objectName:index===1?"engineeringPlayerGrade":"engineeringEngineerCap";text:modelData[1];size:21;strong:true;
                                    color:index===1?view.accessInk(view.person.access):FlightTheme.paper}}
                        }
                    }
                    Repeater {
                        model:view.dossier(view.person.unlock)
                        ColumnLayout {
                            required property var modelData
                            Layout.fillWidth:true;spacing:4
                            Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
                            RowLayout {Layout.fillWidth:true;spacing:8;Layout.topMargin:3
                                Glyph {symbol:modelData[0];Layout.preferredWidth:16;Layout.preferredHeight:16;color:FlightTheme.ink}
                                Label {text:modelData[1].toUpperCase();color:FlightTheme.bright}}
                            Txt {Layout.fillWidth:true;text:modelData[2];size:14}
                        }
                    }
                }
            }
        }
    }
}
