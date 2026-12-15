import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: page
    objectName: "steamFindings"
    property int stage: 0

    readonly property var policy: panel.dot.initiative?.policy
    readonly property var list: steam.findings.filter(f => stage === 0 ? f.state === "new" : stage === 1 ? f.state === "deferred" : !["new", "deferred"].includes(f.state))
    spacing: 12
    RowLayout {
        Layout.fillWidth: true
        SteamTitle {
            text: "Находки Dot"
            size: 22
        }
        Choice {
            model: ["Steam", "Все источники", "GitHub"]
            currentIndex: steam.findingSource
            onActivated: i => {
                steam.findingSource = i;
                steam.discoveries();
            }
        }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        Repeater {
            model: ["Новые", "Отложенные", "Обработанные"]
            SteamButton {
                required property int index
                required property string modelData
                text: modelData
                selected: index === page.stage
                onClicked: page.stage = index
            }
        }
    }
    Card {
        Layout.fillWidth: true
        pad: 14
        visible: !shell.dotEnabled || !panel.dot.initiative?.subscription?.subscribed || !page.policy?.sources?.includes("steam")
        SteamNote {
            text: !shell.dotEnabled ? "Dot выключен. Данные Steam доступны независимо." : panel.dot.initiative?.subscription?.state === "pr_testing" ? "PR Testing работает изолированно. Доставка событий Dot отключена." : !panel.dot.initiative?.subscription?.subscribed ? "Нет активной подписки на события Dot." : "Включите Steam в источниках инициативы Dot и проверьте разрешения."
        }
        SteamButton {
            variant: "link"
            text: "Открыть настройки Dot"
            onClicked: {
                shell.dotTab = 4;
                shell.initiativeSection = 2;
                shell.go("modules", "dot");
            }
        }
    }
    SteamNote {
        text: steam.pending.findings ? "Читаем находки…" : !shell.dotEnabled || !steam.dataSet.findings ? "" : !page.list.length ? "В этом разделе нет находок на загруженных страницах." : ""
    }
    Repeater {
        model: page.list
        Card {
            id: entry
            required property var modelData
            readonly property bool github: modelData.source === "github"
            readonly property string key: modelData.app_id ? "steam:" + modelData.app_id : ""
            readonly property var item: (steam.dataSet.wishes?.data || []).concat(steam.dataSet.library?.data || []).find(x => x.metadata.game_key === key)
            property bool why: false
            Layout.fillWidth: true
            pad: 7
            GridLayout {
                columns: steam.compact ? 1 : 2
                Layout.fillWidth: true
                columnSpacing: 14
                SteamCover {
                    visible: !entry.github
                    hero: true
                    shade: false
                    url: entry.item?.metadata.cover_url.value || ""
                    Layout.fillWidth: true
                    Layout.preferredWidth: 300
                    Layout.minimumWidth: 0
                    implicitHeight: steam.compact ? 120 : 170
                    Layout.fillHeight: true
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 500
                    Layout.minimumWidth: 0
                    Layout.margins: 12
                    spacing: 9
                    RowLayout {
                        Layout.fillWidth: true
                        DotMark {
                            Layout.preferredWidth: 25
                            Layout.preferredHeight: 25
                        }
                        SteamNote {
                            text: (entry.github ? "GitHub" : "Steam · " + ({
                                        store_recommendation: "Рекомендация",
                                        deal: "Скидки и цены",
                                        interesting_update: "Обновление",
                                        return_to_game: "Вернуться в игру"
                                    })[entry.modelData.kind]) + " · " + S.stamp(entry.modelData.observed_at * 1000)
                            color: Theme.blue
                        }
                    }
                    SteamTitle {
                        text: entry.modelData.title || "Находка Dot"
                        size: 20
                    }
                    SteamNote {
                        text: entry.modelData.summary || ""
                        size: 15
                    }
                    RowLayout {
                        visible: entry.modelData.kind === "deal" && !!entry.item?.price?.value
                        Layout.fillWidth: true
                        SteamTitle {
                            text: S.priceLabel(entry.item)
                            size: 20
                            color: Theme.green
                        }
                        Txt {
                            visible: !!entry.item?.price?.value?.reference
                            text: S.money(entry.item?.price?.value?.reference)
                            color: Theme.muted
                            font.strikeout: true
                        }
                        Badge {
                            visible: !!entry.item?.price?.value?.discount_pct
                            ink: Theme.green
                            text: "−" + (entry.item?.price?.value?.discount_pct || "") + " %"
                        }
                        Txt {
                            text: S.estimate(entry.item, steam.fx, steam.clock)
                            visible: !!text
                            color: Theme.blue
                        }
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 7
                        SteamButton {
                            text: entry.github ? "Открыть в Dot" : "Открыть отчёт"
                            variant: "primary"
                            onClicked: entry.github ? panel.openDiscovery(entry.modelData.id) : panel.messageDetails(entry.modelData.report_message_id)
                        }
                        SteamButton {
                            visible: !!entry.key && steam.connected
                            text: entry.modelData.kind === "deal" ? "К цене и истории" : "К игре"
                            onClicked: {
                                steam.openGame(entry.key);
                                if (entry.modelData.kind === "deal")
                                    steam.selectWish(entry.key);
                            }
                        }
                        SteamButton {
                            visible: !entry.github && entry.modelData.state === "new"
                            text: "Отложить"
                            onClicked: steam.ask("decision", "discovery_defer", {
                                key: entry.modelData.id,
                                changes: {
                                    source: "steam"
                                }
                            })
                        }
                        SteamButton {
                            visible: !entry.github && entry.modelData.state !== "archived"
                            text: "В архив"
                            onClicked: steam.ask("decision", "discovery_archive", {
                                key: entry.modelData.id
                            })
                        }
                    }
                    SteamButton {
                        visible: !entry.github
                        variant: "link"
                        text: "Почему Dot это предложил"
                        glyph: "caret-down"
                        onClicked: entry.why = !entry.why
                    }
                    SteamNote {
                        visible: entry.why
                        text: "Источник · " + (entry.item ? S.title(entry.item.metadata) : "Steam") + " · " + S.stamp(entry.modelData.observed_at * 1000) + ". Подробности и основания — в связанном отчёте Dot."
                    }
                }
            }
        }
    }
    SteamButton {
        visible: !!steam.dataSet.findings?.next_cursor
        enabled: !steam.pending.findings
        text: "Более ранние находки"
        onClicked: steam.discoveries(true)
    }
}
