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
    component PetButton: MarvinButton {
        onVisualFocusChanged: {
            if (!visualFocus) return;
            const view = shell.briefingScroll;
            const top = mapToItem(view, 0, 0).y;
            const bottom = top + height;
            const delta = top < 6 ? top - 6 : Math.max(0, bottom + 6 - view.height);
            if (delta) {
                view.cancelFlick();
                view.contentY = Math.max(0, Math.min(view.contentHeight - view.height,
                                                     view.contentY + delta));
            }
        }
    }
    Card {
        Layout.fillWidth: true
        pad: editor.width < 530 ? 10 : 16
        Txt { text: "Marvin Pets"; strong: true; size: 17 }
        Flow {
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 6
            Repeater {
                model: [["pet", "Питомец"], ["waveform", "Классическая волна"], ["off", "Выключено"]]
                PetButton {
                    required property var modelData
                    objectName: "presentation-" + modelData[0]
                    text: modelData[1]
                    selected: panel.preferences.petPresentation === modelData[0]
                    Accessible.checkable: true
                    Accessible.checked: selected
                    onClicked: panel.preference("petPresentation", modelData[0])
                }
            }
        }
        GridLayout {
            visible: panel.preferences.petPresentation === "pet"
            Layout.fillWidth: true
            columns: width >= 554 ? 8 : width >= 274 ? 4 : 2
            uniformCellWidths: true
            columnSpacing: 6; rowSpacing: 6
            Repeater {
                model: [["koda","Кода","Код, кофе и сарказм"], ["iva","Ива","Неугомонная изобретательница"],
                        ["orbi","Орби","Штурман и любительница звёзд"], ["nimi","Ними","Любопытная исследовательница"],
                        ["sol","Соль","Заботливая садовница"], ["mira","Мира","Хранительница историй"],
                        ["rin","Рин","Музыкант с вечным ритмом в голове"], ["sei","Сэй","Спокойный чайный мастер"]]
                PetButton {
                    id: resident
                    required property var modelData
                    objectName: "pet-" + modelData[0]
                    implicitWidth: 62; implicitHeight: 68
                    Layout.fillWidth: true
                    hint: modelData[2]
                    Accessible.name: modelData[1] + " · " + hint
                    Accessible.checkable: true
                    Accessible.checked: selected
                    selected: panel.preferences.petCharacter === modelData[0]
                    onClicked: panel.preference("petCharacter", modelData[0])
                    contentItem: Column {
                        spacing: 2
                        Image {
                            anchors.horizontalCenter: parent.horizontalCenter
                            width: 40; height: 36
                            fillMode: Image.PreserveAspectFit
                            readonly property int cropLeft: ({iva: 86, koda: 96, mira: 76, nimi: 100,
                                                          orbi: 99, rin: 99, sei: 85, sol: 100})[resident.modelData[0]]
                            sourceClipRect: Qt.rect(cropLeft, 2, 150, 126)
                            asynchronous: true
                            source: visible ? "../pets/assets/redraw/" + resident.modelData[0] + ".png" : ""
                        }
                        Txt {
                            anchors.horizontalCenter: parent.horizontalCenter
                            text: resident.modelData[1]; color: resident.ink; size: 14
                        }
                    }
                }
            }
        }
        Flow {
            visible: panel.preferences.petPresentation === "pet"
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 6
            Txt { text: "Размер"; height: 37; verticalAlignment: Text.AlignVCenter; color: Theme.muted }
            Repeater {
                model: [96, 144, 192]
                PetButton {
                    required property int modelData
                    objectName: "pet-size-" + modelData
                    text: modelData + " px"
                    Accessible.name: "Размер питомца " + text
                    Accessible.checkable: true
                    Accessible.checked: selected
                    selected: panel.preferences.petSize === modelData
                    onClicked: panel.setNumber("petSize", modelData)
                }
            }
        }
        Txt {
            visible: panel.preferences.petPresentation === "pet"
            Layout.fillWidth: true
            color: Theme.muted
            size: 13
            text: panel.preferences.animations
                ? "Нажмите на питомца на «Обзоре», чтобы поздороваться. Когда он вернётся к занятию, нажмите ещё раз — он покажет, чем занят."
                : "Сейчас питомец неподвижен. Чтобы увидеть жесты и реплики, включите анимации интерфейса."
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
                Txt { text: "Предпросмотр"; strong: true; size: 17; Layout.fillWidth: true }
                MarvinButton {
                    objectName: "sample-boot"
                    glyph: "play"
                    text: "Запуск"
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
            Layout.fillWidth:true; title:"Анимации интерфейса"; description:"Движение, переходы и запуск"
            Switcher { objectName:"profile-motion"; checked:panel.preferences.animations; label:"Анимации интерфейса"; onClicked:panel.preference("animations",!panel.preferences.animations) }
        }
        SettingRow {
            visible: !!panel.preferences.animations; Layout.fillWidth:true; title:"Интенсивность"; description:panel.preferences.effectIntensity+"%"
            RangeControl { objectName:"profile-intensity"; implicitWidth:Math.min(165,editor.width*.31); from:30;to:150;stepSize:1; value:panel.preferences.effectIntensity; onMoved:panel.setNumber("effectIntensity",Math.round(value)) }
        }
        SettingRow {
            Layout.fillWidth:true; title:"Звук запуска"
            Switcher { objectName:"profile-sound";checked:panel.preferences.sound;label:"Звук запуска";onClicked:panel.preference("sound",!panel.preferences.sound) }
        }
        SettingRow {
            visible: !!panel.preferences.sound; Layout.fillWidth:true; title:"Громкость"; description:panel.preferences.volume+"%"
            RangeControl { objectName:"profile-volume"; implicitWidth:Math.min(165,editor.width*.31);from:0;to:100;stepSize:1;value:panel.preferences.volume;onMoved:panel.setNumber("volume",Math.round(value)) }
        }
    }
}
