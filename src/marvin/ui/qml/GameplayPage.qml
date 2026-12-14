import QtQuick
import QtQuick.Layouts
import "."

ColumnLayout {
    id: page
    objectName: "gameplayPage"
    spacing: 14
    readonly property var view: panel.gameplayView || ({})
    property int section: 0
    Component.onCompleted: { panel.watchGameplay(true); section=panel.gameplayDetailSection; }
    Component.onDestruction: panel.watchGameplay(false)
    SectionTitle {
        Layout.fillWidth: true; title: view.system || qsTranslate("GameplayPage", "Flight"); glyph: "edgpt-emblem"
        subtitle: !view.commander ? qsTranslate("GameplayPage", "Waiting for Commander data") :
                  view.commander + "   ·   " + (view.fresh ? qsTranslate("GameplayPage", "Current session") : qsTranslate("GameplayPage", "Latest observations"))
    }
    MarvinButton {
        objectName: "openFlightCommand"
        text: qsTranslate("GameplayPage", "Open Command"); glyph: "corners-out"
        onClicked: panel.openFlightCommand()
    }
    Tabs {
        Layout.fillWidth: true; labels: [qsTranslate("GameplayPage", "Tracker"), qsTranslate("GameplayPage", "Timeline"), qsTranslate("GameplayPage", "Notifications")]; selected: page.section
        onPick: index => page.section = index
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 0; spacing: 12
        SectionTitle { title: qsTranslate("GameplayPage", "Route"); glyph: "crosshair" }
        Txt { Layout.fillWidth: true; visible: !!view.target; text: qsTranslate("GameplayPage", "FSD target · ") + (view.target || ""); color: Theme.muted }
        GameplayCard { Layout.fillWidth: true; visible: !!view.route?.title; record: view.route || ({}) }
        Txt { visible: !view.route?.title; text: qsTranslate("GameplayPage", "No confirmed route"); color: Theme.muted }
        SectionTitle { title: qsTranslate("GameplayPage", "Active missions"); glyph: "flag" }
        Repeater { model: view.missions || []; GameplayCard { required property var modelData; Layout.fillWidth: true; record: modelData } }
        Txt { visible: !(view.missions || []).length; text: qsTranslate("GameplayPage", "No active missions observed"); color: Theme.muted }
        RowLayout {
            visible: !!view.more_missions || !!view.mission_offset
            MarvinButton { text: qsTranslate("GameplayPage", "Back"); enabled: !!view.mission_offset; onClicked: panel.gameplayPage(-6, 0) }
            MarvinButton { text: qsTranslate("GameplayPage", "Next"); enabled: !!view.more_missions; onClicked: panel.gameplayPage(6, 0) }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 1; spacing: 10
        Repeater {
            model: page.section === 1 ? view.history || [] : []
            ColumnLayout {
                required property var modelData; Layout.fillWidth: true; spacing: 3
                Txt { Layout.fillWidth: true; color: Theme.muted; size: 12
                    text: (modelData.source.source_time ? Qt.formatDateTime(new Date(modelData.source.source_time), "dd.MM.yyyy hh:mm:ss") : qsTranslate("GameplayPage", "Time unknown")) + "   ·   " +
                          (modelData.live ? qsTranslate("GameplayPage", "Observed in game") : qsTranslate("GameplayPage", "Archive")) }
                GameplayCard { Layout.fillWidth: true; record: modelData }
            }
        }
        Txt { visible: !(view.history || []).length; text: qsTranslate("GameplayPage", "No game events on this page"); color: Theme.muted }
        RowLayout {
            visible: !!view.more_history || !!view.history_offset
            MarvinButton { text: qsTranslate("GameplayPage", "Newer"); enabled: !!view.history_offset; onClicked: panel.gameplayPage(0, -12) }
            MarvinButton { text: qsTranslate("GameplayPage", "Older"); enabled: !!view.more_history; onClicked: panel.gameplayPage(0, 12) }
        }
    }
    ColumnLayout {
        Layout.fillWidth: true; visible: page.section === 2; spacing: 12
        FlightHotkeySetting { Layout.fillWidth: true }
        RowLayout {
            MarvinButton { text: panel.preferences.gameplayEnabled ? qsTranslate("GameplayPage", "Notifications on") : qsTranslate("GameplayPage", "Notifications off")
                selected: panel.preferences.gameplayEnabled; onClicked: panel.preference("gameplayEnabled", !panel.preferences.gameplayEnabled) }
            MarvinButton { text: qsTranslate("GameplayPage", "Quiet mode"); selected: panel.preferences.gameplayQuiet
                onClicked: panel.preference("gameplayQuiet", !panel.preferences.gameplayQuiet) }
        }
        Txt { text: qsTranslate("GameplayPage", "Categories"); strong: true }
        Flow { Layout.fillWidth: true; spacing: 6
            Repeater { model: [["missions",qsTranslate("GameplayPage", "Missions")],["navigation",qsTranslate("GameplayPage", "Navigation")],["warnings",qsTranslate("GameplayPage", "Warnings")],["combat",qsTranslate("GameplayPage", "Combat")],
                               ["inventory",qsTranslate("GameplayPage", "Materials")],["exploration",qsTranslate("GameplayPage", "Research")],["station",qsTranslate("GameplayPage", "Stations")],["commander",qsTranslate("GameplayPage", "Commander")]]
                MarvinButton { required property var modelData; text: modelData[1]
                    selected: (panel.preferences.gameplayCategories || []).includes(modelData[0])
                    onClicked: panel.toggleGameplayCategory(modelData[0]) }
            }
        }
        Txt { text: qsTranslate("GameplayPage", "Notification and post-jump display time"); strong: true }
        RowLayout { Repeater { model: [3,5,10]; MarvinButton { required property int modelData; text: modelData + qsTranslate("GameplayPage", " s")
            selected: panel.preferences.gameplaySeconds === modelData; onClicked: panel.preference("gameplaySeconds", modelData) } } }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: qsTranslate("GameplayPage", "When plotting or changing a route, HUD stays visible for ") +
                  (panel.preferences.gameplaySeconds * 1.4).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "g", 2) +
                  qsTranslate("GameplayPage", " s. Command stays open until closed.")
        }
        Card {
            Layout.fillWidth: true; pad: 14
            SectionTitle { title: qsTranslate("GameplayPage", "Game HUD position"); glyph: "desktop" }
            RowLayout {
                Layout.fillWidth: true; spacing: 14
                Rectangle {
                    id: preview; implicitWidth: 126; implicitHeight: 72; radius: 5
                    color: Theme.bg; border.color: Theme.border
                    readonly property int corner: panel.preferences.gameplayInherit ? panel.preferences.anchor : panel.preferences.gameplayAnchor
                    Tile { anchors.centerIn: parent; glyph: "rocket-launch"; implicitHeight: 28; implicitWidth: 28; opacity: .45 }
                    Rectangle { width: 32; height: 12; radius: 2; color: Theme.blue
                        x: 5 + (preview.width - width - 10)*(preview.corner % 3)/2
                        y: 5 + (preview.height - height - 10)*Math.floor(preview.corner/3)/2 }
                }
                Choice {
                    id: cornerChoice; Layout.fillWidth: true; objectName: "gameplayCorner"
                    readonly property var anchorsList: [-1,0,2,6,8]
                    model: [qsTranslate("GameplayPage", "Match Marvin notifications"),qsTranslate("GameplayPage", "Top left"),qsTranslate("GameplayPage", "Top right"),qsTranslate("GameplayPage", "Bottom left"),qsTranslate("GameplayPage", "Bottom right")]
                    currentIndex: panel.preferences.gameplayInherit ? 0 : anchorsList.indexOf(panel.preferences.gameplayAnchor)
                    displayText: currentIndex < 0 ? qsTranslate("GameplayPage", "Saved position") : model[Math.max(0,currentIndex)]
                    onActivated: index => panel.preference("gameplayCorner", anchorsList[index])
                }
            }
        }
        Txt { text: qsTranslate("GameplayPage", "Warning thresholds"); strong: true }
        Repeater { model: [[qsTranslate("GameplayPage", "Fuel"),"gameplayFuel",1,10,1,qsTranslate("GameplayPage", " t")],[qsTranslate("GameplayPage", "Hull"),"gameplayHull",10,90,5,"%"]]
            RowLayout { required property var modelData; Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: modelData[0] + "   " + panel.preferences[modelData[1]] + modelData[5] }
                MarvinButton { text: "−"; enabled: panel.preferences[modelData[1]] > modelData[2]; onClicked: panel.preference(modelData[1], Math.max(modelData[2],panel.preferences[modelData[1]] - modelData[4])) }
                MarvinButton { text: "+"; enabled: panel.preferences[modelData[1]] < modelData[3]; onClicked: panel.preference(modelData[1], Math.min(modelData[3],panel.preferences[modelData[1]] + modelData[4])) }
            }
        }
    }
}
