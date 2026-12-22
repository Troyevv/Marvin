import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: board
    required property var hub
    readonly property var host: hub.host
    readonly property var dataView: hub.info.deliveries || ({})
    property string stopping: ""
    spacing: 10

    function browse(group, page, id) {
        host.deliveryGroup = group
        host.deliveryPage = page
        host.deliveryId = id || ""
        host.deliveryOffset = 0
        stopping = ""
        host.refresh()
    }
    function change(row, verb, priority) {
        const fields = {verb:verb}
        if (verb === "priority") fields.priority = priority
        stopping = ""
        host.issue("x4_delivery", {snapshot_id:row.session,view_id:row.id,condition:fields})
    }

    component Label: Txt { Layout.fillWidth:true; Layout.minimumWidth:0; size:13; color:Theme.muted }
    component Button: MarvinButton { typeSize:13; implicitHeight:32; enabled:board.hub.ready }
    component Divider: Rectangle { Layout.fillWidth:true; implicitHeight:1; color:Theme.border }

    RowLayout {
        Label { text:"Доставки"; size:18; strong:true; color:Theme.text }
        Button { objectName:"x4NewDelivery"; text:"Новая доставка"; variant:"primary"
            enabled:board.hub.ready && !board.dataView.hint && !!board.hub.info.live
            onClicked:board.hub.newDelivery() }
    }
    Label { text:board.dataView.hint || board.dataView.status || ""; visible:!!text; color:Theme.amber }
    Tabs {
        Layout.fillWidth:true; tabHeight:34
        labels:["В работе","Очередь","Проблемы","История"]
        counts:board.dataView.counts || []
        selected:board.host.deliveryGroup
        onPick:i => board.browse(i, 0)
    }
    Label {
        visible:!list.count && !board.dataView.hint
        text:["Нет активных рейсов. Добавьте доставку или откройте очередь.",
              "Нет ожидающих заданий. После подтверждения рейс появится в работе.",
              "Нет заданий, требующих внимания.","Завершённых заданий пока нет."][board.host.deliveryGroup]
    }
    Repeater {
        id:list
        model:board.dataView.selected === board.host.deliveryGroup ? board.dataView.items || [] : []
        ColumnLayout {
            id:row
            required property var modelData
            required property int index
            readonly property var job: modelData
            readonly property bool expanded: board.host.deliveryId === job.id
            Layout.fillWidth:true; spacing:7
            Divider { visible:row.index>0 }
            RowLayout {
                Label { text:row.job.title; size:16; strong:true; color:Theme.text }
                Txt { text:row.job.label; size:13; color:row.job.state === "completed" ? Theme.green :
                      row.job.state === "active" ? Theme.blue : Theme.amber }
            }
            Label { text:row.job.detail; color:Theme.text }
            RowLayout {
                Label { text:row.job.batch ? "Дефицит модуля  " + (row.job.shortfall ?? "—") + " ед." :
                        "На складе  " + (row.job.current ?? "—") + " / " + row.job.target + " ед." }
                Txt { text:"Доставлено  " + row.job.delivered + (row.job.batch ? " / "+row.job.target : "") + " ед."; size:13; color:Theme.text }
            }
            Rectangle {
                Layout.fillWidth:true; implicitHeight:5; radius:3; color:Theme.raised
                Rectangle {
                    height:parent.height; radius:3
                    width:parent.width * Math.min(1, (row.job.batch ? row.job.delivered : (row.job.current || 0)) / row.job.target)
                    color:row.job.state === "completed" ? Theme.green : Theme.blue
                }
            }
            Repeater {
                model:row.job.legs
                Label { required property string modelData; text:modelData; color:Theme.blue }
            }
            Label { visible:row.job.count > row.job.legs.length; text:"Ещё рейсов  " + (row.job.count-row.job.legs.length) }
            Label { text:row.job.problems.join("\n"); visible:!!text; color:Theme.amber }
            Label { text:row.job.reason; visible:!!text; color:row.job.closed ? Theme.muted : Theme.amber }
            Flow {
                Layout.fillWidth:true; spacing:8
                Choice {
                    visible:!row.job.closed && row.job.state !== "review"
                    implicitHeight:32; model:board.hub.priorities; currentIndex:row.job.priority
                    Accessible.name:"Приоритет доставки"
                    enabled:board.hub.ready
                    onActivated:i => board.change(row.job,"priority",i)
                }
                Button {
                    visible:!row.job.closed && row.job.state !== "review"
                    enabled:board.hub.ready && (row.job.state === "active" || (!row.job.recovering && !row.job.pending && !board.dataView.hint))
                    text:row.job.state === "active" ? (row.job.pending ? "Отозвать и приостановить" : "Пауза") : "Возобновить"
                    onClicked:board.change(row.job,row.job.state === "active" ? "pause" : "resume")
                }
                Button {
                    text:row.expanded ? "Свернуть" : "Подробности"
                    onClicked:board.browse(board.host.deliveryGroup,board.dataView.page,row.expanded ? "" : row.job.id)
                }
                Button {
                    visible:!row.job.closed && row.expanded
                    enabled:board.hub.ready
                    text:"Завершить"; variant:"link"; onClicked:board.stopping = row.job.id
                }
            }
            RowLayout {
                visible:board.stopping === row.job.id
                Label { text:"Прекратить сопровождение? Приказы в игре останутся в силе."; color:Theme.amber }
                Button { text:"Прекратить"; variant:"danger"; onClicked:board.change(row.job,"stop") }
                Button { text:"Назад"; onClicked:board.stopping = "" }
            }
            Label { visible:row.expanded; text:"Оставить у отправителя   " + row.job.keep + " ед.\n" + row.job.ships.join("   /   ") }
            Label { visible:row.expanded && row.job.pending
                text:"Пауза отзывает ожидающий приказ в Operations. Если X4 уже приняла приказ, он останется в игре." }
            RowLayout {
                visible:row.expanded && row.job.total > row.job.pageSize
                Button { text:"Новее"; enabled:board.hub.ready && row.job.offset>0
                    onClicked:{ board.host.deliveryOffset = Math.max(0,row.job.offset-row.job.pageSize); board.host.refresh() } }
                Label { text:(row.job.offset+1)+"–"+(row.job.offset+row.job.history.length)+" из "+row.job.total }
                Button { text:"Ранее"; enabled:board.hub.ready && row.job.offset+row.job.pageSize < row.job.total
                    onClicked:{ board.host.deliveryOffset = row.job.offset+row.job.pageSize; board.host.refresh() } }
            }
            Repeater {
                model:row.job.history
                Label {
                    required property var modelData
                    text:new Date(modelData.at*1000).toLocaleString(Qt.locale("ru_RU"), "dd.MM hh:mm") +
                         "   " + modelData.text + (modelData.order ? "   ·   приказ " + modelData.order : "") +
                         (modelData.operation ? "\nОперация " + modelData.operation : "")
                }
            }
        }
    }
    RowLayout {
        visible:board.dataView.pages > 1
        Button { text:"Назад"; enabled:board.dataView.page > 0
            onClicked:board.browse(board.host.deliveryGroup,board.dataView.page-1) }
        Label { text:((board.dataView.page || 0)+1)+" из "+(board.dataView.pages || 1) }
        Button { text:"Далее"; enabled:board.dataView.page+1 < board.dataView.pages
            onClicked:board.browse(board.host.deliveryGroup,board.dataView.page+1) }
    }
    Divider {}
}
