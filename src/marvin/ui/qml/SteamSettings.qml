import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: settings
    objectName: "steamSettings"
    property string confirm: ""
    property bool rights: false
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: steam.checking ? "Проверка подключения" : "Настройки Steam"
            size: steam.compact ? 21 : 28
        }
        SteamButton {
            text: "Изменить"
            variant: "primary"
            glyph: "gear-six"
            onClicked: {
                steam.detail = "setup";
                steam.scrollTop();
            }
        }
    }
    SteamNote {
        text: "Аккаунт •••• " + (steam.profile.steam_id || "").slice(-4) + "  ·  " + S.countries[S.regions.indexOf(steam.profile.country)]
    }
    SteamNote {
        text: steam.checking ? "Настройки сохранены. Состояние каждого источника показано ниже. Для фоновой синхронизации нужны права чтения соответствующих источников." : ""
    }
    SteamButton {
        visible: steam.checking
        text: "К обзору"
        variant: "primary"
        onClicked: steam.go(0)
    }
    GridLayout {
        columns: steam.wide ? 2 : 1
        Layout.fillWidth: true
        columnSpacing: 12
        rowSpacing: 12
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignTop
            spacing: 12
            Card {
                border.width: 0
                Layout.fillWidth: true
                pad: 15
                SteamTitle {
                    text: "Локальное наблюдение"
                }
                SteamNote {
                    text: steam.profile.activity ? "Сессии на этом ПК · папок " + steam.profile.folders.length + "\n" + S.status(steam.status.activity) : "Выключено"
                }
                SteamButton {
                    text: "Приостановить модуль до перезапуска"
                    variant: "link"
                    enabled: !panel.action
                    onClicked: panel.pauseModule("steam", false)
                }
            }
            Card {
                border.width: 0
                Layout.fillWidth: true
                pad: 15
                RowLayout {
                    Layout.fillWidth: true
                    SteamTitle {
                        text: "Источники Steam"
                    }
                    SteamButton {
                        text: "Проверить"
                        variant: "link"
                        onClicked: steam.settings()
                    }
                }
                Repeater {
                    model: [["library", "Библиотека и достижения"], ["wishlist", "Список желаемого"], ["store", "Витрина Steam"], ["news", "Новости"]]
                    ColumnLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        RowLayout {
                            Layout.fillWidth: true
                            Glyph {
                                symbol: !steam.profile[modelData[0]] ? "circle" : steam.status[modelData[0]]?.every(s => s.state === "fresh") ? "check-circle" : "clock"
                                color: !steam.profile[modelData[0]] ? Theme.muted : symbol === "clock" ? Theme.amber : Theme.green
                            }
                            SteamTitle {
                                text: modelData[1]
                                size: 16
                            }
                            SteamButton {
                                visible: !!steam.profile[modelData[0]] && ["library", "wishlist"].includes(modelData[0])
                                text: "Обновить"
                                variant: "link"
                                enabled: !steam.busy
                                onClicked: steam.sync(modelData[0])
                            }
                        }
                        SteamNote {
                            text: steam.profile[modelData[0]] ? S.status(steam.status[modelData[0]]) : "Отключено"
                        }
                    }
                }
                SteamNote {
                    text: "Выбранные источники обновляются в фоне при включённом модуле и действующих правах чтения. Цены в желаемом имеют приоритет. Закрытие окна не останавливает сбор."
                }
                Entry {
                    id: replacement
                    visible: !!steam.profile.library
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: "Новый ключ Steam Web API"
                    maximumLength: 128
                }
                SteamButton {
                    visible: !!steam.profile.library
                    text: "Обновить ключ"
                    enabled: !!replacement.text.trim() && !steam.busy
                    onClicked: {
                        steam.save("key", {}, replacement.text.trim());
                        replacement.clear();
                    }
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            Layout.minimumWidth: 0
            Layout.alignment: Qt.AlignTop
            spacing: 12
            Card {
                border.width: 0
                Layout.fillWidth: true
                pad: 15
                SteamTitle {
                    text: "Разрешения Dot и MCP"
                }
                SteamNote {
                    text: "Локальный сбор не выдаёт права на чтение. Разрешено разделов — " + panel.grants.filter(g => g.owner === "steam" && g.enabled).length + " из 4."
                }
                SteamButton {
                    selected: settings.rights
                    text: settings.rights ? "Свернуть" : "Настроить доступ"
                    objectName: "steamAccess"
                    onClicked: settings.rights = !settings.rights
                }
                Repeater {
                    model: settings.rights ? panel.grants.filter(g => g.owner === "steam") : []
                    GrantRow {
                        required property var modelData
                        Layout.fillWidth: true
                        grantName: modelData.name
                    }
                }
            }
            SteamFx {}
            Card {
                border.width: 0
                Layout.fillWidth: true
                pad: 15
                SteamTitle {
                    text: "Цены и уведомления"
                }
                SteamNote {
                    text: steam.profile.alerts ? "Включены · скидки и релизы" + (steam.profile.notify_news?.length ? " · публикации" : "") : "Уведомления выключены"
                }
                SteamButton {
                    text: "Настроить источники"
                    variant: "link"
                    onClicked: {
                        steam.detail = "setup";
                        steam.scrollTop();
                    }
                }
            }
        }
    }
    Card {
        border.width: 0
        Layout.fillWidth: true
        pad: 15
        SteamTitle {
            text: "Подключение Steam"
        }
        SteamNote {
            text: settings.confirm === "clear" ? "Будут удалены ключ и история этого аккаунта на устройстве. Восстановить их из интерфейса нельзя." : "При отключении сбор прекратится, ключ удалится и разрешения будут отозваны. История останется на этом ПК."
        }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            SteamButton {
                visible: !settings.confirm
                objectName: "steamDisconnect"
                text: "Отключить…"
                onClicked: settings.confirm = "disconnect"
            }
            SteamButton {
                visible: !settings.confirm
                text: "Очистить историю…"
                variant: "danger"
                onClicked: settings.confirm = "clear"
            }
            SteamButton {
                visible: !!settings.confirm
                text: "Отмена"
                onClicked: settings.confirm = ""
            }
            SteamButton {
                objectName: "steamConfirm"
                visible: !!settings.confirm
                enabled: !steam.busy
                text: settings.confirm === "clear" ? "Удалить и отключить" : "Подтвердить отключение"
                variant: "danger"
                onClicked: steam.save(settings.confirm)
            }
        }
    }
}
