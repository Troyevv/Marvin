import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Disclosure {
    id: view
    required property string scopeId
    required property string folder
    required property string scan
    property string ticket: ""
    property var result: ({})
    readonly property var methods:["read","copy","move","create_text","replace_text","recycle","delete","cleanup","empty_recycle"]
    readonly property string method:methods[choice.currentIndex]||"read"
    readonly property bool plan:method!=="read"
    function grant(name) {return panel.grants.some(g=>g.name===name && g.enabled)}
    readonly property bool allowed:plan ? grant("operations") && grant("system_file_changes") : grant("system_file_read")
    title:"Работа с файлами и очистка"
    Pair { Layout.fillWidth:true; label:"Область";value:view.folder }
    Choice { id:choice;Layout.fillWidth:true;model:["Посмотреть фрагмент файла","Скопировать","Переместить","Создать текст","Заменить текст","В Корзину","Удалить окончательно","Очистить кандидатов сканирования","Очистить Корзину в выбранной области"]; onCurrentIndexChanged:view.result=({}) }
    Entry { id:path;visible: !["cleanup","empty_recycle"].includes(view.method); Layout.fillWidth:true;maximumLength:2048;placeholderText:"Путь относительно выбранной папки" }
    Entry { id:dest;visible:["copy","move"].includes(view.method);Layout.fillWidth:true;maximumLength:2048;placeholderText:"Новый относительный путь" }
    TextArea { id:body; visible:["create_text","replace_text"].includes(view.method); Layout.fillWidth:true; wrapMode:TextEdit.Wrap; placeholderText:"Текст файла"; color:Theme.text; background:Rectangle {color:Theme.bg;radius:6;border.color:Theme.border} }
    RowLayout {visible:!view.plan;Layout.fillWidth:true
        Entry {id:offset; Layout.fillWidth:true;placeholderText:"Смещение в байтах";text:"0";validator:IntValidator {bottom:0} }
        Entry {id:length; Layout.fillWidth:true;placeholderText:"Количество байтов";text:"4096";validator:IntValidator {bottom:1;top:8192} }
    }
    Txt {visible:!view.allowed;Layout.fillWidth:true;wrapMode:Text.Wrap;color:Theme.amber;text:view.plan?"В настройках доступа разрешите изменения файлов и планы системных операций.":"В настройках доступа разрешите чтение файла с разовым подтверждением."}
    MarvinButton {text:view.plan?"Посмотреть план":"Запросить просмотр";variant:"primary"
        enabled:view.allowed && !view.ticket && (view.method==="cleanup"?!!view.scan:view.method==="empty_recycle"||!!path.text)
        onClicked:{
            let data={method:view.method,root:view.folder,scope_id:view.scopeId,path:path.text||"."}
            if(dest.visible)data.destination=dest.text
            if(body.visible)data.text=body.text
            if(!view.plan){data.offset=Number(offset.text);data.length=Number(length.text)}
            if(view.method==="cleanup")data.scan=view.scan
            view.result=({});view.ticket=panel.inspectPage("local_file_action",data)
        }
    }
    Connections {target:panel; function onInspectionReady(id,data){if(id===view.ticket){view.ticket="";view.result=data}}}
    Txt { visible:!!text; Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;text:view.result.error?Theme.error(view.result.error):view.result.preview??"" }
    onAllowedChanged:{ticket="";result=({})}
    onFolderChanged:{ticket="";result=({})}
}

