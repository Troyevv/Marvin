import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    property string sample: "idle"
    property var states: ["boot","idle","listen","work","answer","voice","done","alert","offline"]
    property var stateNames: ["Запуск","Ожидание","Приём запроса","Анализ","Ответ","Голосовой вывод","Завершено","Предупреждение","Потеря связи"]
    spacing: 16
    GridLayout {
        Layout.fillWidth: true; columns: editor.width < 530 ? 1 : 2; uniformCellWidths:true; columnSpacing:14; rowSpacing:10
        Repeater {
            model:["marvin","covas"]
            MarvinButton {
                id: option
                required property string modelData
                objectName:"profile-"+modelData
                Layout.fillWidth:true; implicitHeight:80
                selected: Theme.profile===modelData
                Accessible.name: "Профиль "+modelData.toUpperCase()
                onClicked: { panel.preference("assistant",modelData); editor.sample="idle"; }
                contentItem: RowLayout {
                    Item { Layout.fillWidth:true }
                    Brand { profile:option.modelData; implicitWidth:171; implicitHeight:38 }
                    Item { Layout.fillWidth:true }
                    Glyph { visible:option.selected; symbol:"check-circle";color: Theme.blue }
                }
            }
        }
    }
    SignalStage {
        id: preview
        objectName:"profilePreview"
        Layout.fillWidth:true; Layout.preferredHeight: Math.min(315,Math.max(195,editor.width*.29))
        mode:editor.sample; demonstration:true
        onSkip: editor.sample="idle"
    }
    Txt { text:"Состояния предпросмотра"; strong:true; size:17 }
    Flow {
        Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height; spacing:7
        Repeater {
            model:editor.states
            MarvinButton {
                required property string modelData
                required property int index
                objectName:"sample-"+modelData
                text:editor.stateNames[index]
                selected:editor.sample===modelData
                onClicked: { if (editor.sample===modelData) preview.reset(); else editor.sample=modelData; }
            }
        }
    }
    Card {
        Layout.fillWidth:true; spacing:16
        SettingRow {
            Layout.fillWidth:true; title:"Анимации интерфейса"; description:"Движение, переходы и запуск"
            Switcher { objectName:"profile-motion"; checked:panel.preferences.animations; label:"Анимации интерфейса"; onClicked:panel.preference("animations",!panel.preferences.animations) }
        }
        SettingRow {
            Layout.fillWidth:true; title:"Интенсивность"; description:panel.preferences.effectIntensity+"%"
            RangeControl { objectName:"profile-intensity"; implicitWidth:Math.min(165,editor.width*.31); from:30;to:150;stepSize:1; value:panel.preferences.effectIntensity; onMoved:panel.setNumber("effectIntensity",Math.round(value)) }
        }
        SettingRow {
            Layout.fillWidth:true; title:"Звук запуска"
            Switcher { objectName:"profile-sound";checked:panel.preferences.sound;label:"Звук запуска";onClicked:panel.preference("sound",!panel.preferences.sound) }
        }
        SettingRow {
            Layout.fillWidth:true; title:"Громкость"; description:panel.preferences.volume+"%"
            RangeControl { objectName:"profile-volume"; implicitWidth:Math.min(165,editor.width*.31);from:0;to:100;stepSize:1;value:panel.preferences.volume;onMoved:panel.setNumber("volume",Math.round(value)) }
        }
    }
}
