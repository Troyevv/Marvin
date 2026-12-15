import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Steam.js" as S

ColumnLayout {
    id: library
    readonly property alias list: games
    function visibleApps() {
        const first = Math.max(0, Math.floor((games.contentY - games.originY) / games.lineSize));
        return rows.slice(first, first + Math.min(24, Math.ceil(games.height / games.lineSize) + 1)).map(g => g.metadata.app_id);
    }
    objectName: "steamLibrary"
    readonly property var result: steam.dataSet.library
    readonly property var rows: result?.data || []
    spacing: 11
    RowLayout {
        Layout.fillWidth: true
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            SteamTitle {
                visible: !steam.compact
                text: "Библиотека"
                size: 28
            }
            SteamNote {
                visible: !steam.compact || steam.showLibraryFilters
                text: (library.result?.panel?.total != null ? "Игр в выборке · " + library.result.panel.total + "   " : "") + (steam.status.library?.[0]?.state === "fresh" ? S.status(steam.status.library) : "")
            }
        }
        SteamButton {
            visible: !!steam.profile.library && (!steam.compact || steam.showLibraryFilters || !library.rows.length)
            text: "Обновить"
            glyph: "arrows-clockwise"
            enabled: !steam.busy
            onClicked: steam.sync("library")
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Entry {
            id: query
            objectName: "steamSearch"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            placeholderText: "Поиск по библиотеке"
            text: steam.search
            maximumLength: 120
            onTextEdited: {
                steam.search = text;
                delay.restart();
            }
            onAccepted: {
                delay.stop();
                library.reset();
            }
        }
        SteamButton {
            text: steam.compact ? "Фильтры" : "Фильтры и сортировка"
            glyph: "caret-down"
            selected: steam.showLibraryFilters
            onClicked: steam.showLibraryFilters = !steam.showLibraryFilters
        }
    }
    Timer {
        id: delay
        interval: 280
        onTriggered: library.reset()
    }
    function reset() {
        steam.listY = 0;
        games.positionViewAtBeginning();
        steam.library();
    }
    GridLayout {
        Layout.fillWidth: true
        visible: steam.showLibraryFilters
        columns: steam.compact ? 1 : 3
        Choice {
            Layout.fillWidth: true
            model: ["Последний запуск", "По названию", "Игровое время", "Сначала старые"]
            currentIndex: steam.sort
            onActivated: i => {
                steam.sort = i;
                library.reset();
            }
        }
        Repeater {
            model: ["genres", "categories"]
            Choice {
                required property string modelData
                readonly property var options: library.result?.panel?.[modelData] || ({})
                readonly property var ids: Object.keys(options).filter((k, i, keys) => genres || keys.findIndex(j => options[j] === options[k]) === i).sort((a, b) => options[a].localeCompare(options[b]))
                readonly property bool genres: modelData === "genres"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                model: [genres ? "Все жанры" : "Все категории"].concat(ids.map(k => options[k]))
                currentIndex: (genres ? ids.indexOf(String(steam.genre)) : ids.findIndex(k => options[k] === steam.category)) + 1
                onActivated: i => {
                    if (genres)
                        steam.genre = Number(ids[i - 1] || 0);
                    else
                        steam.category = options[ids[i - 1]] || "";
                    library.reset();
                }
            }
        }
    }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        visible: !steam.compact || steam.showLibraryFilters
        Repeater {
            model: ["Все", "Установленные", "Не запускались", "Давно не играл", "Недавно играл"]
            SteamButton {
                required property int index
                required property string modelData
                text: modelData
                selected: steam.quick === index
                onClicked: {
                    steam.quick = index;
                    library.reset();
                }
            }
        }
    }
    SteamNote {
        text: steam.quick === 3 ? "Последний запуск не менее 90 дней назад." : steam.quick === 4 ? "Запуск за последние 14 дней." : steam.quick === 1 && !steam.profile.activity ? "Для определения установки включите локальное наблюдение." : ""
    }
    SteamState {
        section: "library"
        flag: "library"
        emptyText: steam.search || steam.quick || steam.genre || steam.category ? "По этим условиям игр нет" : "Библиотека пуста"
    }
    SteamNote {
        text: library.result?.status === "partial" && (steam.quick || steam.genre || steam.category) ? "В выборку входят только игры с подтверждёнными полями фильтра." : ""
    }
    Card {
        border.width: 0
        Layout.fillWidth: true
        visible: library.rows.length > 0
        pad: 6
        spacing: 3
        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 12
            Layout.rightMargin: 43
            spacing: 15
            visible: steam.wide
            SteamNote {
                text: "Игра"
            }
            Repeater {
                model: ["На этом ПК", "Последний запуск", "В Steam", "Достижения"]
                Txt {
                    required property string modelData
                    required property int index
                    text: modelData
                    size: 13
                    color: Theme.muted
                    Layout.preferredWidth: [119, 141, 103, 118][index]
                }
            }
        }
        ListView {
            id: games
            objectName: "steamGames"
            clip: true
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            readonly property int lineSize: steam.width >= 1060 ? 92 : 80
            readonly property int lines: Math.max(3, Math.floor(((steam.viewport?.height || 720) - (steam.loadingGames ? 455 : 355)) / lineSize))
            Layout.preferredHeight: Math.min(count, steam.compact ? 3 : lines) * lineSize
            snapMode: ListView.SnapToItem
            model: library.rows
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: MarvinScrollBar {}
            Component.onCompleted: Qt.callLater(() => contentY = steam.listY)
            delegate: SteamRow {
                id: gameRow
                required property var modelData
                width: games.width
                height: games.lineSize
                readonly property var meta: modelData.metadata
                readonly property var count: library.result?.panel?.counts?.[meta.game_key]
                readonly property string played: modelData.last_played_at.value ? S.stamp(modelData.last_played_at.value) : modelData.lifetime_minutes.value === 0 ? "Нет запусков" : "Нет данных"
                Accessible.name: S.title(meta)
                onClicked: {
                    steam.listY = games.contentY;
                    steam.openGame(meta.game_key);
                }
                SteamCover {
                    large: steam.artFor(gameRow.meta.game_key, "library")
                    url: gameRow.meta.cover_url.value || ""
                    implicitWidth: steam.compact ? 62 : steam.width >= 1060 ? 144 : 100
                    implicitHeight: steam.compact ? 32 : steam.width >= 1060 ? 68 : 47
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    SteamTitle {
                        text: S.title(gameRow.meta)
                        maximumLineCount: 2
                        elide: Text.ElideRight
                        ToolTip.visible: truncated && gameRow.hovered
                        ToolTip.text: text
                        size: steam.compact ? 15 : 17
                    }
                    SteamNote {
                        text: steam.wide ? S.tags(gameRow.meta.genres.value) : gameRow.played
                        maximumLineCount: 1
                        elide: Text.ElideRight
                    }
                }
                Txt {
                    visible: steam.wide
                    Layout.preferredWidth: 119
                    size: 13
                    color: gameRow.modelData.installed.value ? Theme.green : Theme.muted
                    text: gameRow.modelData.installed.value == null ? "Нет данных" : gameRow.modelData.installed.value ? "Установлена" : "Не установлена"
                }
                Txt {
                    visible: steam.wide
                    Layout.preferredWidth: 141
                    size: 13
                    color: Theme.muted
                    text: gameRow.played
                }
                Txt {
                    Layout.preferredWidth: steam.compact ? 80 : 103
                    strong: true
                    size: 14
                    text: S.lifetime(gameRow.modelData.lifetime_minutes.value)
                }
                ColumnLayout {
                    visible: steam.wide
                    Layout.preferredWidth: 118
                    Layout.maximumWidth: 118
                    spacing: 6
                    Txt {
                        size: 14
                        color: gameRow.count ? Theme.text : Theme.muted
                        text: gameRow.count?.[1] === 0 ? "Нет достижений" : gameRow.count ? (gameRow.count[0] ?? "—") + " / " + (gameRow.count[1] ?? "—") : "Нет данных"
                    }
                    SteamProgress {
                        earned: gameRow.count?.[0]
                        total: gameRow.count?.[1]
                    }
                }
                Glyph {
                    symbol: "caret-right"
                    implicitWidth: 16
                    implicitHeight: 16
                }
            }
        }
        SteamButton {
            text: steam.pending.library ? "Загрузка…" : "Ещё игры"
            variant: "link"
            enabled: !steam.pending.library
            visible: !!library.result?.next_cursor || !!library.result?.panel?.has_more
            onClicked: steam.library(true)
        }
    }
}
