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
                    text: "Удалённый доступ"
                    strong: true
                    size: 17
                }
                Txt {
                    text: panel.grants.some(g => g.enabled) ? "ChatGPT может запрашивать разрешённые инструменты." :
                                                              "Для каждого действия выберите срок доступа. Постоянные правила сохраняются в этом профиле."
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
            MarvinButton {
                text: "Отключить доступ"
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
            text: "Ядро и сообщения"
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
        SectionTitle { Layout.fillWidth:true;title:"Рабочий стол";glyph:"desktop-focus";ink:Theme.moduleStyle("desktop").ink }
        GrantRow { Layout.fillWidth:true;grantName:"desktop_metadata" }
        GrantRow { Layout.fillWidth:true;grantName:"desktop_capture";description:"Снимки требуют подтверждения, кроме запросов через личный туннель с активной автономной сессией." }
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
                text: "Система"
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
            SectionTitle { Layout.fillWidth:true; objectName:"fileScopeHeading"; title:"Разрешённые файловые области";subtitle:"Каждую папку или диск можно отозвать отдельно." }
            Repeater {
                model:shell.modules.find(m=>m.name==="system")?.file_scopes||[]
                RowLayout {required property var modelData;Layout.fillWidth:true
                    Txt {Layout.fillWidth:true;text:modelData.path;wrapMode:Text.WrapAnywhere}
                    MarvinButton {text:"Отозвать";variant:"danger";onClicked:panel.revokeFileScope(modelData.id)}
                }
            }
            Txt {Layout.fillWidth:true;visible:!!text;color:Theme.amber;text:shell.modules.find(m=>m.name==="system")?.file_scope_error||""}
            Flow {Layout.fillWidth:true; Layout.preferredHeight:childrenRect.height;spacing:8
                MarvinButton {text:"Добавить папку или диск";onClicked:panel.chooseFiles()}
                MarvinButton {text:"Все локальные диски…";onClicked:panel.allowFixedDisks()}
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "operations"
                description: "Сессия от 10 минут до 2 часов разрешает обычные команды. Через личный туннель она также охватывает разрешённые снимки экрана."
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
                description: "Игровые проекции, история, отчёты и совместимые запросы."
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_guidance"
                description: (!permission.available ? "Модуль выключен. " :
                              permission.scope === "always" && !permission.enabled ? "Доступ приостановлен. " : "") +
                             "Для выбора и отмены цели через ChatGPT нужно также разрешить чтение игровых данных. " +
                             "При выборе цели Marvin автоматически заменит содержимое буфера обмена названием системы."
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_engineering_plan_write"
                description: "Каждое изменение плана требует чтения игровых данных и разового решения в Marvin."
            }
            GrantRow {
                Layout.fillWidth: true
                grantName: "edgpt_knowledge"
                description: "Чтение и ведение заметок. Архивирование подтверждается отдельно."
            }
        }
    }
    Card {
        Layout.fillWidth: true
        spacing: 16
        Txt {
            text: "Чувствительные данные"
            size: 17
            strong: true
        }
        CodexGrant { Layout.fillWidth: true }
        GrantRow {
            Layout.fillWidth: true
            grantName: "image"
            description: "Один снимок тестового окна после отдельного решения."
        }
        Disclosure {
            Layout.fillWidth: true; title: "Недоступные разрешения"
            SettingRow {
                Layout.fillWidth: true
                title: "Буфер обмена"
                description: "Отдельное согласие на передачу · R4"
                Switcher {
                    enabled: false
                    label: "Буфер обмена"
                }
            }
        }
        Notice {
            Layout.fillWidth: true
            message: "Кто отправил запрос через туннель, неизвестно. Следующая передача требует нового решения."
        }
    }
}
