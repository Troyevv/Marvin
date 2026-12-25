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
        DotMark {
            visible: !steam.compact
            Layout.preferredWidth: 44
            Layout.preferredHeight: 44
        }
        SteamTitle {
            text: "Находки Dot"
            size: steam.compact ? 20 : 28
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
    SteamNote {
        visible: shell.dotEnabled && steam.findingSource !== 2 && !!page.policy
        text: !page.policy?.sources?.includes("steam") ? "" :
              !page.policy?.categories?.includes("games") ? "Для находок Steam включите категорию «Игры» в инициативе Dot." :
              !page.policy.discovery || !["active", "companion"].includes(page.policy.level) ?
              "Для поиска новых игр включите самостоятельные исследования Dot в активном режиме или режиме компаньона." :
              "Dot ищет новые игры с учётом библиотеки и желаемого. Для поиска нужны свежие списки и доступ к витрине."
    }
    SteamNote {
        visible: steam.connected && steam.findingSource !== 2 && !steam.profile.news
        text: "Новости отключены. Чтобы отслеживать обновления игр, включите «Официальные новости» в настройках Steam."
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
        border.width: 0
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
        text: steam.pending.findings && !steam.dataSet.findings ? "Читаем находки…" : !shell.dotEnabled || !steam.dataSet.findings ? "" : !page.list.length ? "В этом разделе нет находок на загруженных страницах." : ""
    }
    Repeater {
        model: page.list
        Card {
            id: entry
            border.width: 0
            required property var modelData
            readonly property bool github: modelData.source === "github"
            readonly property string key: modelData.app_id ? "steam:" + modelData.app_id : ""
            readonly property var item: (steam.dataSet.wishes?.data || []).concat(steam.dataSet.library?.data || []).find(x => x.metadata.game_key === key)
            property bool why: false
            Layout.fillWidth: true
            pad: steam.compact ? 14 : 22
            color: Qt.tint(Theme.surface, Qt.alpha(Theme.warm ? Theme.amber : Theme.green, .045))
            GridLayout {
                columns: steam.compact ? 1 : 2
                Layout.fillWidth: true
                columnSpacing: 14
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 500
                    Layout.minimumWidth: 0
                    Layout.margins: 2
                    spacing: 12
                    RowLayout {
                        Layout.fillWidth: true
                        DotMark {
                            Layout.preferredWidth: 32
                            Layout.preferredHeight: 32
                        }
                        SteamNote {
                            objectName: "steamFindingType"
                            text: (entry.github ? "GitHub" : "Steam  /  " + (({
                                            store_recommendation: "Рекомендация",
                                            deal: "Скидки и цены",
                                            interesting_update: "Обновление",
                                            return_to_game: "Вернуться в игру"
                                        })[entry.modelData.kind] || "Находка Dot")) + "   ·   " + S.stamp(entry.modelData.observed_at * 1000)
                            color: Theme.warm ? Theme.blue : Theme.green
                            strong: true
                        }
                    }
                    SteamTitle {
                        text: [entry.item?.metadata?.title?.value, entry.modelData.title || "Находка Dot"].filter(Boolean).join(" · ")
                        size: steam.compact ? 20 : 25
                    }
                    SteamNote {
                        text: entry.modelData.summary || ""
                        size: 15
                    }
                    Flow {
                        spacing: 14
                        visible: entry.modelData.kind === "deal" && !!entry.item?.price?.value
                        Layout.fillWidth: true
                        Txt {
                            strong: true
                            text: S.priceLabel(entry.item)
                            size: steam.compact ? 20 : 25
                            color: Theme.green
                        }
                        Txt {
                            visible: !!entry.item?.price?.value?.discount_pct && !!entry.item?.price?.value?.reference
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
                            variant: "ghost"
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
                            variant: "ghost"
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
                SteamCover {
                    visible: !entry.github && !!entry.item?.metadata.cover_url.value
                    hero: true
                    shade: false
                    large: steam.artFor(entry.item?.metadata?.game_key, "wishes")
                    url: entry.item?.metadata.cover_url.value || ""
                    Layout.fillWidth: true
                    Layout.preferredWidth: 255
                    Layout.minimumWidth: 0
                    implicitHeight: steam.compact ? 126 : 195
                    Layout.fillHeight: true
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
