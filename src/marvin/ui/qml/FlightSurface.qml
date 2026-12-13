import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

FlightFrame {
    id:root
    required property var body
    required property var sample
    required property bool active
    required property bool compact
    signal overview()
    readonly property var pos:active && sample.current && body.separation || ({})
    readonly property bool measured:typeof pos.nearest_m==="number"
    readonly property bool known:typeof sample.distance_m==="number"
    readonly property int remaining:measured && known ? Math.max(0,sample.distance_m-pos.nearest_m) : 0
    readonly property bool complete:sample.state==="complete"
    readonly property bool skipped:(body.skipped_genera||[]).includes(sample.genus)
    readonly property bool canMark:!!sample.genus && ((body.genera||[]).some(g=>g.token===sample.genus)||!!sample.stage)
    readonly property var count:sample.stage ? sample.progress : 0
    property string feedback:""
    readonly property string selection:[body.system_address,body.body_id,sample.genus,sample.id].join("/")
    onSelectionChanged:feedback=""
    Connections {
        target:panel.stations
        function onSurfaceMarked(ok){root.feedback=ok?"Отметка сохранена":"Контекст изменился · повторите выбор"}
    }
    function next(){
        if(complete)return "Анализ завершён. Выберите другой род или продолжайте полёт."
        if(body.skipped || skipped)return "Пропущено по вашему выбору. Можно вернуться позже."
        if(sample.state==="interrupted")return "Цикл прерван. Сверьте состояние проб в игре."
        if(count===null)return "Нет начала цикла. Число проб неизвестно."
        if(count===3)return "Третья проба отмечена. Ожидается Analyse."
        if(!count)return body.dss?"Сверьте фильтр DSS и осмотрите местность с корабля или ТРП. Для пробы выйдите пешком.":"Уточните род через DSS. Зона сигнала не указывает точную позицию."
        if(!measured)return pos.reason==="missing_sample_position"?"Нет надёжной позиции пробы. Сверьте расстояние по сканеру.":"Нет свежей позиции на этом теле. Сверьте сканер."
        if(!known)return "Норма вида неизвестна. Сверьте сканер."
        return remaining?"Удалитесь от ближайшей пробы.":"Порог достигнут. Проверьте генетическое разнообразие сканером."
    }
    component Note:Txt { Layout.fillWidth:true;size:root.compact?13:15;color:FlightTheme.muted }
    Flickable {
        anchors.fill:parent;anchors.margins:root.compact?10:16
        clip:true;contentWidth:width;contentHeight:field.implicitHeight
        boundsBehavior:Flickable.StopAtBounds;ScrollBar.vertical:MarvinScrollBar {}
        ColumnLayout {
            id:field;width:parent.width-5;spacing:root.compact?7:12
            RowLayout {
                Note {text:"ПОЛЕВОЙ АНАЛИЗАТОР";size:root.compact?12:14;font.letterSpacing:.7;color:FlightTheme.bright}
                Txt {visible:field.width>280;text:"SCAN ORGANIC";size:11;color:FlightTheme.muted}
            }
            RowLayout {
                Layout.fillWidth:true;spacing:root.compact?4:12
                Item {
                    Layout.preferredWidth:Math.min(178,field.width*.47)
                    Layout.preferredHeight:width
                    Canvas {
                        anchors.fill:parent
                        property real ratio:root.measured && root.known ? Math.min(1,root.pos.nearest_m/root.sample.distance_m) : 0
                        property color accent:root.measured && root.known && !root.remaining?FlightTheme.good:FlightTheme.ink
                        onRatioChanged:requestPaint()
                        onAccentChanged:requestPaint()
                        onPaint:{
                            const c=getContext("2d"),r=width*.41,start=.75*Math.PI,end=1.5*Math.PI
                            c.reset();c.translate(width/2,height/2)
                            c.strokeStyle=FlightTheme.edge.toString();c.lineWidth=width*.038
                            c.beginPath();c.arc(0,0,r,start,start+end);c.stroke()
                            c.strokeStyle=accent.toString()
                            if(ratio>0){c.beginPath();c.arc(0,0,r,start,start+end*ratio);c.stroke()}
                            c.lineWidth=1;c.rotate(start);c.beginPath()
                            for(let i=0;i<=54;++i){
                                c.moveTo(r+width*.04,0);c.lineTo(r+width*(i%6?.058:.085),0);c.rotate(end/54)
                            }
                            c.stroke()
                        }
                    }
                    Column {
                        anchors.centerIn:parent;width:parent.width*.73
                        Txt {objectName:"sampleRange";width:parent.width;horizontalAlignment:Text.AlignHCenter;text:FlightTheme.number(root.pos.nearest_m," м");strong:true;color:FlightTheme.paper;size:Math.min(26,parent.width*.24);fontSizeMode:Text.HorizontalFit;minimumPixelSize:12}
                        Txt {width:parent.width;horizontalAlignment:Text.AlignHCenter;text:"от пробы";size:root.compact?10:13;color:FlightTheme.muted}
                    }
                }
                ColumnLayout {
                    spacing:4;Layout.fillWidth:true
                    Note {text:!root.measured || !root.known?"Разнесение":root.remaining?"Ещё отойти":"Порог пройден";color:FlightTheme.bright;strong:true}
                    Note {text:root.measured && root.known?FlightTheme.number(root.remaining," м"):FlightTheme.number(root.sample.distance_m," м");size:root.compact?19:25;strong:true;color:FlightTheme.paper}
                    Note {text:!root.known?"Нет нормы":root.measured?"Порог "+root.sample.distance_m+" м":"Норма вида";size:12}
                }
            }
            Note {objectName:"sampleProgress";text:root.complete?"3 из 3 · собрано":root.count===null?"Счётчик неизвестен":root.count+" из 3 образцов";size:root.compact?18:22;strong:true;color:root.complete?FlightTheme.good:FlightTheme.paper}
            Note {text:root.next()}
            RowLayout {
                Layout.fillWidth:true;spacing:4
                Repeater {
                    model:["Log","Sample","Analyse"]
                    ColumnLayout {
                        required property string modelData
                        Layout.fillWidth:true;Layout.preferredWidth:1;spacing:3
                        Rectangle {Layout.fillWidth:true;implicitHeight:4;color:(root.sample.steps||[]).some(s=>s.event===parent.modelData)?FlightTheme.ink:FlightTheme.edge}
                        Txt {text:parent.modelData;color:FlightTheme.bright;size:12}
                    }
                }
            }
            Note {visible:root.measured && (root.pos.distances_m||[]).length>1;text:"До проб  "+(root.pos.distances_m||[]).join(" м   ·   ")+" м";size:13}
            Rectangle {Layout.fillWidth:true;implicitHeight:1;color:FlightTheme.edge}
            FlightButton {
                objectName:"sampleGenus";Layout.fillWidth:true;visible:root.canMark && (!root.complete || root.skipped)
                enabled:root.active;text:root.skipped?"Вернуть род":"Пропустить род"
                background:FlightFrame {arrow:true;cut:13;selected:true;focused:parent.visualFocus;lit:parent.hovered}
                onClicked:panel.stations.markSurface(root.body.system_address,root.body.body_id,root.sample.genus,!root.skipped)
            }
            FlightButton {objectName:"sampleBody";Layout.fillWidth:true;enabled:root.active;text:root.body.skipped?"Вернуть тело":"Пропустить тело";onClicked:panel.stations.markSurface(root.body.system_address,root.body.body_id,"",!root.body.skipped)}
            Note {visible:!!root.feedback;text:root.feedback;size:12}
            FlightButton {text:"К анализу системы";glyph:"planet";onClicked:root.overview()}
            Note {text:"Journal · Status · EDEXO\nБазовая цена без бонусов";size:12}
        }
    }
}
