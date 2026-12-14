import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: accessPage
    spacing: 18
    Card {
        Layout.fillWidth: true
        Layout.minimumHeight: accessPage.width < 820 ? 164 : 106
        pad: 18
        RowLayout {
            Layout.fillWidth: true
            spacing: 14
            Tile {
                glyph: "shield-check"
            }
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: qsTranslate("AccessPage", "Remote access")
                    strong: true
                    size: 17
                }
                Txt {
                    text: panel.grants.some(g => g.enabled) ? qsTranslate("AccessPage", "ChatGPT can request permitted tools.") :
                                                              qsTranslate("AccessPage", "Choose how long each permission lasts. Permanent rules are saved in this profile.")
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
            MarvinButton {
                text: qsTranslate("AccessPage", "Disable access")
                glyph: "power"
                variant: "danger"
                enabled: !panel.action && (panel.grants.some(g => g.enabled) || shell.tunnel.process === "running" || !!shell.tunnel.stage)
                onClicked: panel.stopAccess()
            }
        }
    }
    Card {
        Layout.fillWidth: true
        spacing: 14
        Txt {
            text: qsTranslate("AccessPage", "Core and messages")
            size: 17
            strong: true
        }
        Repeater {
            model: ["read", "message", "write"]
            GrantRow {
                required property string modelData
                Layout.fillWidth: true
                grantName: modelData
            }
        }
    }
    Card {
        Layout.fillWidth:true
        SectionTitle { Layout.fillWidth:true;title:qsTranslate("AccessPage", "Desktop");glyph:"desktop-focus";ink:Theme.moduleStyle("desktop").ink }
        GrantRow { Layout.fillWidth:true;grantName:"desktop_metadata" }
        GrantRow { Layout.fillWidth:true;grantName:"desktop_capture";description:qsTranslate("AccessPage", "Each frame and recipient require separate consent.") }
    }
    GridLayout {
        Layout.fillWidth: true
        columns: accessPage.width < 820 ? 1 : 2
        uniformCellWidths: true
        columnSpacing: 18
        rowSpacing: 16
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 266
            spacing: 16
            Txt {
                text: qsTranslate("AccessPage", "System")
                size: 17
                strong: true
            }
            Repeater {
                model: ["system_inventory", "system_app_inventory", "system_app_control", "system_command", "system_command_admin", "system_network", "system_event_metadata", "system_file_metadata", "system_file_analysis", "system_file_read", "system_file_changes"]
                GrantRow {
                    required property string modelData
                    Layout.fillWidth: true
                    grantName: modelData
                }
            }
            SectionTitle { Layout.fillWidth:true; objectName:"fileScopeHeading"; title:qsTranslate("AccessPage", "Allowed file locations");subtitle:qsTranslate("AccessPage", "You can revoke each folder or drive separately.") }
            Repeater {
                model:shell.modules.find(m=>m.name==="system")?.file_scopes||[]
                RowLayout {required property var modelData;Layout.fillWidth:true
                    Txt {Layout.fillWidth:true;text:modelData.path;wrapMode:Text.WrapAnywhere}
                    MarvinButton {text:qsTranslate("AccessPage", "Revoke");variant:"danger";onClicked:panel.revokeFileScope(modelData.id)}
                }
            }
            Txt {Layout.fillWidth:true;visible:!!text;color:Theme.amber;text:shell.modules.find(m=>m.name==="system")?.file_scope_error||""}
            Flow {Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height;spacing:8
                MarvinButton {text:qsTranslate("AccessPage", "Add folder or drive");onClicked:panel.chooseFiles()}
                MarvinButton {text:qsTranslate("AccessPage", "All local drives…");onClicked:panel.allowFixedDisks()}
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "operations"
                description: qsTranslate("AccessPage", "For standard commands, you can start a 10-minute session in the confirmation window.")
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "jobs"
            }
        }
        Card {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 266
            spacing: 16
            Txt {
                text: "EDGPT"
                size: 17
                strong: true
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_read"
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_game"
                description: qsTranslate("AccessPage", "Game views, history, reports and compatible queries.")
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_guidance"
                description: (!permission.available ? qsTranslate("AccessPage", "Module disabled. ") :
                              permission.scope === "always" && !permission.enabled ? qsTranslate("AccessPage", "Access paused. ") : "") +
                             qsTranslate("AccessPage", "To set or clear a target via ChatGPT, also allow reading game data. ") +
                             qsTranslate("AccessPage", "Selecting a target replaces the clipboard contents with the system name.")
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_knowledge"
                description: qsTranslate("AccessPage", "Read and edit notes. Archiving requires separate confirmation.")
            }
        }
    }
    Card {
        Layout.fillWidth: true
        spacing: 16
        Txt {
            text: qsTranslate("AccessPage", "Sensitive data")
            size: 17
            strong: true
        }
        CodexGrant { Layout.fillWidth: true }
        GrantRow {
            Layout.fillWidth: true
            grantName: "image"
            description: qsTranslate("AccessPage", "One screenshot of the test window after separate approval.")
        }
        Disclosure {
            Layout.fillWidth: true; title: qsTranslate("AccessPage", "Unavailable permissions")
            SettingRow {
                Layout.fillWidth: true
                title: qsTranslate("AccessPage", "Clipboard")
                description: qsTranslate("AccessPage", "Separate consent to share · R4")
                Switcher {
                    enabled: false
                    label: qsTranslate("AccessPage", "Clipboard")
                }
            }
        }
        Notice {
            Layout.fillWidth: true
            message: qsTranslate("AccessPage", "The sender of the tunnel request is unknown. The next transfer requires fresh consent.")
        }
    }
}
