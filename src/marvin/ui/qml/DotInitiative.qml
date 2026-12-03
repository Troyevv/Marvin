import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var controller
    readonly property var snapshot: controller.snapshot.initiative || ({})
    readonly property var p: snapshot.policy || ({})
    readonly property var sub: snapshot.subscription || ({})
    readonly property var labels: ({ development:"Разработка", games:"Игры", system:"Система", news:"Новости", everyday:"Общение", calendar:"Календарь", tasks:"Задачи" })
    property bool settingsOpen: false
    property string responding: ""
    function save(key,value) {
        let patch = {}; patch[key] = value; panel.dotAction("initiative_settings","",patch)
    }
    function flip(key,value) {
        let old = p[key] || []; save(key,old.includes(value) ? old.filter(x => x !== value) : old.concat(value))
    }
    DotDiscoveries { Layout.fillWidth: true; initiative: page.snapshot; visible: !!page.p.discovery || (page.snapshot.discoveries?.items || []).length > 0 }
    ActionCenter { Layout.fillWidth: true; queue: page.snapshot.operations || ({}) }
    Txt {
        Layout.fillWidth: true; color: Theme.muted
        text: "Доступен план тестовых маркеров Core на Windows. Для очистки диска и управления автозагрузкой требуются поставщики R3."
    }
    Card {
        Layout.fillWidth: true
        RowLayout {
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: "Инициатива Dot"; strong: true; size: 19 }
            MarvinButton { text: page.settingsOpen ? "Скрыть настройки" : "Настроить"; onClicked: page.settingsOpen = !page.settingsOpen }
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: page.p.level === "off" ? "Только ответы на запросы." : page.sub.subscribed ?
                  "Событийная подписка активна." : "Для доставки подключите событийную задачу Dot."
        }
        ColumnLayout {
            visible: page.settingsOpen || !!page.sub.pending_url
            Layout.fillWidth: true
            Txt { Layout.fillWidth: true; text: page.sub.pending_url || "Событие задачи Dot · marvin.context.significant_event" }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 6
                MarvinButton { visible: !!page.sub.pending_url; text: "Разрешить этот адрес"; onClicked: panel.dotAction("approve_initiative",page.sub.pending_url,{}) }
                MarvinButton { visible: page.sub.approved === true; text: "Отозвать подписку"; onClicked: panel.dotAction("forget_initiative","",{}) }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true; visible: page.settingsOpen
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 6
                Repeater {
                    model: [["off","Только ответы"],["important","Важные уведомления"],["active","Активный помощник"],["companion","Проактивный компаньон"]]
                    MarvinButton { required property var modelData; text: modelData[1]; selected: page.p.level === modelData[0]; onClicked: page.save("level",modelData[0]) }
                }
            }
            Repeater {
                model: [["categories","Передача событий в Dot"],["priority_categories","Важные категории"],["delegate_categories","Передача фактов в Codex"]]
                ColumnLayout {
                    id: group
                    required property var modelData
                    Layout.fillWidth: true
                    Txt { text: group.modelData[1]; strong: true }
                    Flow {
                        Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 4
                        Repeater {
                            model: Object.keys(page.labels)
                            MarvinButton {
                                required property string modelData
                                text: page.labels[modelData]; selected: (page.p[group.modelData[0]] || []).includes(modelData)
                                onClicked: page.flip(group.modelData[0],modelData)
                            }
                        }
                    }
                }
            }
            Repeater {
                model: [["interval","Интервал уведомлений, с",1,86400],["per_day","Уведомлений за 24 часа",1,100],
                        ["quiet_start","Тихие часы · начало",0,23],["quiet_end","Тихие часы · конец",0,23],
                        ["debounce","Выдержка события, с",0,300],["cooldown","Интервал повторов, с",1,86400],
                        ["research_per_day","Исследований за 24 часа",1,24],["research_interval","Интервал исследований, с",60,86400],
                        ["tasks_per_day","Задач Codex за 24 часа",1,20],["task_interval","Интервал задач, с",1,86400],
                        ["reserve_percent","Резерв лимита, %",1,99],["task_timeout","Дедлайн задачи, с",10,900]]
                RowLayout {
                    id: setting
                    required property var modelData
                    Layout.fillWidth: true
                    Txt { text: setting.modelData[1]; Layout.fillWidth: true }
                    DotNumber { label: setting.modelData[1]; from: setting.modelData[2]; to: setting.modelData[3]; value: page.p[setting.modelData[0]] ?? from; onValueModified: page.save(setting.modelData[0],value) }
                }
            }
            RowLayout {
                Txt { text: "Важные события в тихие часы"; Layout.fillWidth: true }
                Switcher { label: "Важные события в тихие часы"; checked: !!page.p.important_in_quiet; onClicked: page.save("important_in_quiet",!page.p.important_in_quiet) }
            }
            RowLayout {
                Txt { text: "Разрешить делегирование в Codex"; Layout.fillWidth: true }
                Switcher { label: "Разрешить делегирование в Codex"; checked: !!page.p.delegate; onClicked: page.save("delegate",!page.p.delegate) }
            }
            RowLayout {
                Txt { text: "Самостоятельные исследования Dot"; Layout.fillWidth: true }
                Switcher { label: "Самостоятельные исследования Dot"; checked: !!page.p.discovery; onClicked: page.save("discovery",!page.p.discovery) }
            }
            Entry {
                Layout.fillWidth: true; placeholderText: "Разрешённые проекты · owner/repo через запятую"
                text: (page.p.repositories || []).join(", ")
                onEditingFinished: page.save("repositories",text.split(",").map(x=>x.trim()).filter(Boolean))
            }
            Txt { text: "Максимальный reasoning Codex"; strong: true }
            Flow {
                Layout.fillWidth: true; Layout.preferredHeight: childrenRect.height; spacing: 5
                Repeater { model: ["low","medium","high","xhigh"]
                    MarvinButton { required property string modelData; text: modelData; selected: page.p.max_effort === modelData; onClicked: page.save("max_effort",modelData) }
                }
            }
            Entry { Layout.fillWidth: true; placeholderText: "Модель из локального каталога Codex"; text: page.p.model || ""; onEditingFinished: page.save("model",text || null) }
            MarvinButton {
                text: page.p.paused_until > Date.now()/1000 ? "Возобновить инициативу" : "Пауза на один час"
                onClicked: page.save("paused_until",page.p.paused_until > Date.now()/1000 ? 0 : Date.now()/1000+3600)
            }
        }
    }
    Card {
        Layout.fillWidth: true
        Txt { text: "Инициативные сообщения"; strong: true; size: 18 }
        Txt { visible: !(page.snapshot.history || []).length; text: "История событий пуста."; color: Theme.muted }
        Repeater {
            model: page.snapshot.history || []
            ColumnLayout {
                id: event
                required property var modelData
                Layout.fillWidth: true
                Txt { text: event.modelData.kind + " · " + Theme.status(event.modelData.state); strong: true }
                Txt { text: new Date(event.modelData.observed*1000).toLocaleString(Qt.locale("ru_RU")); color: Theme.muted }
                MarvinButton { visible: !!event.modelData.message_id; text: "Открыть сообщение"; onClicked: panel.messageDetails(event.modelData.message_id) }
                MarvinButton { visible: !!event.modelData.message_id; text: "Ответить"; onClicked: page.responding = event.modelData.id }
                RowLayout {
                    visible: page.responding === event.modelData.id; Layout.fillWidth: true
                    Entry { id: reply; Layout.fillWidth: true; maximumLength: 500; placeholderText: "Продолжить обсуждение события" }
                    MarvinButton { text: "Отправить"; enabled: !!reply.text.trim(); onClicked: { panel.dotAction("follow_initiative",event.modelData.id,{question:reply.text}); page.responding = ""; } }
                }
            }
        }
    }
    Card {
        Layout.fillWidth: true
        Txt { text: "Анализ Codex"; strong: true; size: 18 }
        Txt { visible: !(page.snapshot.delegations || []).length; text: "Делегированных задач пока нет."; color: Theme.muted }
        Repeater {
            model: page.snapshot.delegations || []
            ColumnLayout {
                id: delegated
                required property var modelData
                Layout.fillWidth: true
                Txt { Layout.fillWidth: true; text: [delegated.modelData.reason,delegated.modelData.model,delegated.modelData.effort,Theme.status(delegated.modelData.state)].filter(Boolean).join(" · ") }
                Txt { Layout.fillWidth: true; color: Theme.muted; text: "Начало " + new Date(delegated.modelData.created*1000).toLocaleTimeString(Qt.locale("ru_RU")) +
                      (delegated.modelData.finished ? " · " + Math.round(delegated.modelData.finished-delegated.modelData.created) + " с" : "") }
                Txt { Layout.fillWidth: true; visible: !!text; text: delegated.modelData.result || delegated.modelData.error || "" }
                MarvinButton { visible: !delegated.modelData.finished; text: "Отменить задачу"; onClicked: panel.dotAction("cancel_delegation",delegated.modelData.id,{}) }
            }
        }
    }
    MarvinButton { text: "Обновить историю"; onClicked: panel.dotAction("read","",{}) }
}
