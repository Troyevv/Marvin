import QtQuick
import QtQuick.Layouts

Card {
    id: card
    required property var module
    property bool catalog: false
    readonly property bool on: module.state === "running"
    readonly property color ink: Theme.moduleStyle(module.name).ink
    readonly property string stateLabel: panel.transition[module.name] || (module.error ? qsTranslate("ModuleCard", "Error") : module.paused ? qsTranslate("ModuleCard", "Paused until restart") : on ? (module.name === "dot" ? qsTranslate("ModuleCard", "Module enabled") : qsTranslate("ModuleCard", "Running")) : qsTranslate("ModuleCard", "Off"))
    readonly property var indicators: module.name === "system" ?
        [["CPU",Theme.metric(panel.hardware.cpu)+(panel.hardware.cpu == null ? "" : "%")],["RAM",panel.hardware.ramUsed == null ? "—" : Theme.gb(panel.hardware.ramUsed)+qsTranslate("ModuleCard", " GB")],[qsTranslate("ModuleCard", "Disks"),panel.hardware.disks?.length ?? "—"]]
        : module.name === "edgpt" ?
          [[qsTranslate("ModuleCard", "Imported"),module.collector?.done ?? "—"],[qsTranslate("ModuleCard", "Journals"),module.collector?.total ?? "—"],[qsTranslate("ModuleCard", "Source"),module.source_available ? qsTranslate("ModuleCard", "Available") : qsTranslate("ModuleCard", "No data")]]
        : module.name === "desktop" ? [[qsTranslate("ModuleCard", "Snapshots"),panel.grants.some(g=>g.name==="desktop_capture" && g.enabled) ? qsTranslate("ModuleCard", "Allowed") : qsTranslate("ModuleCard", "Blocked")],[qsTranslate("ModuleCard", "Windows"),panel.desktopInventoryState === "ready" ? panel.desktopTargets.filter(t=>t.kind==="window").length : "—"]] : []
    spacing:catalog ? 18 : 12
    pad:catalog ? 20 : 16
    border.color: on ? Qt.tint(Theme.border,Qt.rgba(ink.r,ink.g,ink.b,.18)) : Theme.border
    Behavior on border.color { ColorAnimation { duration:Theme.motion(card,true);easing.type:Theme.easing } }
    RowLayout {
        Layout.fillWidth:true;spacing:10
        DotMark { visible:card.module.name==="dot"; Layout.preferredWidth:42; Layout.preferredHeight:42 }
        Tile { visible:card.module.name!=="dot"; glyph:card.module.icon;ink:card.on ? card.ink : Theme.muted;implicitWidth:42;implicitHeight:42 }
        ColumnLayout {
            Layout.fillWidth:true;spacing:3
            Txt { text:card.module.title;strong:true;size:card.catalog ? 22 : 17;Layout.fillWidth:true }
            Txt { text:card.stateLabel;size:13;color:card.module.error ? Theme.danger : card.on ? Theme.green : Theme.muted }
        }
        Switcher { label:checked ? (card.module.preserve_grants_on_disable ? qsTranslate("ModuleCard", "Disable ")+card.module.title : qsTranslate("ModuleCard", "Disable and revoke permissions: ")+card.module.title) : qsTranslate("ModuleCard", "Enable ")+card.module.title;checked:card.on || !!card.module.paused;enabled:!panel.action;onClicked:panel.module(card.module.name,!(card.on || card.module.paused)) }
    }
    Txt { visible:card.catalog;Layout.fillWidth:true;text:card.module.error || card.module.description;color:Theme.muted;size:15 }
    Rectangle { visible:card.catalog;Layout.fillWidth:true;implicitHeight:1;color:Theme.border }
    ColumnLayout {
        visible:card.catalog && card.module.name==="dot"; Layout.fillWidth:true
        Txt { text:qsTranslate("ModuleCard", "Latest edition"); color:Theme.muted; size:13 }
        Txt { Layout.fillWidth:true; strong:true; text:panel.dot.history?.length ? Theme.observationTime(panel.dot.history[0].received) : panel.dot.preferences ? qsTranslate("ModuleCard", "No publications yet") : qsTranslate("ModuleCard", "Details on module open") }
    }
    ModuleInstrument { visible:card.catalog && card.module.name!=="dot"; module:card.module; Layout.fillWidth:true }
    GridLayout {
        visible:card.catalog; Layout.fillWidth:true; columns:card.width<290 ? 2 : 3;columnSpacing:8;rowSpacing:8
        Repeater {
            model:card.indicators
            ColumnLayout {
                Layout.fillWidth:true;required property var modelData;spacing:5
                Txt { text:modelData[0];color:Theme.muted;size:13;Layout.fillWidth:true }
                Txt { text:String(modelData[1]);strong:true;size:16;Layout.fillWidth:true }
            }
        }
    }
    MarvinButton {
        visible: card.catalog && (card.on || !!card.module.paused)
        enabled: !panel.action && !["starting","stopping"].includes(card.module.state)
        text: card.module.paused ? qsTranslate("ModuleCard", "Resume") : qsTranslate("ModuleCard", "Pause until restart")
        variant: "link"
        onClicked: panel.pauseModule(card.module.name, !!card.module.paused)
    }
    MarvinButton {
        text: qsTranslate("ModuleCard", "Open ")+card.module.title
        variant:"link";glyph:"caret-right";ink:card.ink
        onClicked:shell.go("modules",card.module.name)
    }
}
