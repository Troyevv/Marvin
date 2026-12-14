import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: editor
    property string sample: "idle"
    property var states: ["boot","idle","listen","work","answer","voice","done","alert","offline"]
    property var stateNames: [qsTranslate("Personalisation", "Start"),qsTranslate("Personalisation", "Waiting"),qsTranslate("Personalisation", "Receiving request"),qsTranslate("Personalisation", "Analysis"),qsTranslate("Personalisation", "Response"),qsTranslate("Personalisation", "Voice output"),qsTranslate("Personalisation", "Complete"),qsTranslate("Personalisation", "Warning"),qsTranslate("Personalisation", "Connection lost")]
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
                Accessible.name: qsTranslate("Personalisation", "Profile ")+modelData.toUpperCase()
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
    GridLayout {
        Layout.fillWidth: true
        columns: editor.width >= 780 ? 2 : 1
        columnSpacing: 14
        rowSpacing: 12
        SignalStage {
            id: preview
            objectName: "profilePreview"
            Layout.fillWidth: true
            Layout.preferredWidth: 520
            Layout.preferredHeight: Math.max(195, Math.min(275, width * .48))
            mode: editor.sample
            demonstration: true
            onSkip: editor.sample = "idle"
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 300
            spacing: 9
            RowLayout {
                Layout.fillWidth: true
                Txt { text: qsTranslate("Personalisation", "Preview"); strong: true; size: 17; Layout.fillWidth: true }
                MarvinButton {
                    objectName: "sample-boot"
                    glyph: "play"
                    text: qsTranslate("Personalisation", "Start")
                    selected: editor.sample === "boot"
                    onClicked: { if (editor.sample === "boot") preview.reset(); else editor.sample = "boot"; }
                }
            }
            Flow {
                Layout.fillWidth: true
                Layout.preferredHeight: childrenRect.height
                spacing: 5
                Repeater {
                    model: editor.states.slice(1)
                    MarvinButton {
                        required property string modelData
                        required property int index
                        objectName: "sample-" + modelData
                        text: editor.stateNames[index + 1]
                        typeSize: 14
                        glyph: ["clock", "link", "cpu", "chat-text", "pulse", "check", "warning", "link-break"][index]
                        variant: "ghost"
                        selected: editor.sample === modelData
                        onClicked: { if (editor.sample === modelData) preview.reset(); else editor.sample = modelData; }
                    }
                }
            }
        }
    }
    Card {
        Layout.fillWidth:true; spacing:16
        SettingRow {
            Layout.fillWidth:true; title:qsTranslate("Personalisation", "Interface animations"); description:qsTranslate("Personalisation", "Motion, transitions and startup")
            Switcher { objectName:"profile-motion"; checked:panel.preferences.animations; label:qsTranslate("Personalisation", "Interface animations"); onClicked:panel.preference("animations",!panel.preferences.animations) }
        }
        SettingRow {
            visible: !!panel.preferences.animations; Layout.fillWidth:true; title:qsTranslate("Personalisation", "Intensity"); description:panel.preferences.effectIntensity+"%"
            RangeControl { objectName:"profile-intensity"; implicitWidth:Math.min(165,editor.width*.31); from:30;to:150;stepSize:1; value:panel.preferences.effectIntensity; onMoved:panel.setNumber("effectIntensity",Math.round(value)) }
        }
        SettingRow {
            Layout.fillWidth:true; title:qsTranslate("Personalisation", "Startup sound")
            Switcher { objectName:"profile-sound";checked:panel.preferences.sound;label:qsTranslate("Personalisation", "Startup sound");onClicked:panel.preference("sound",!panel.preferences.sound) }
        }
        SettingRow {
            visible: !!panel.preferences.sound; Layout.fillWidth:true; title:qsTranslate("Personalisation", "Volume"); description:panel.preferences.volume+"%"
            RangeControl { objectName:"profile-volume"; implicitWidth:Math.min(165,editor.width*.31);from:0;to:100;stepSize:1;value:panel.preferences.volume;onMoved:panel.setNumber("volume",Math.round(value)) }
        }
    }
}
