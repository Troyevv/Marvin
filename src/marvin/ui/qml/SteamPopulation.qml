import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: batch
    Layout.fillWidth: true
    spacing: 6
    readonly property var info: steam.tasks.summary
    readonly property var counts: steam.coverage
    readonly property string scopeText: [steam.profile.library ? "библиотека и достижения" : "", steam.profile.wishlist ? "желаемое" : "", steam.profile.store ? "карточки, обложки и цены" : ""].filter(Boolean).join(", ")
    GridLayout {
        columns: steam.compact ? 1 : 2
        Layout.fillWidth: true
        SteamNote {
            objectName: "steamBatchStatus"
            text: steam.loadingGames ? S.populationStatus(batch.info) : steam.confirmLoad ? "Один проход по всей коллекции · " + batch.scopeText + ". Свежие данные будут использованы повторно. Загрузка может занять десятки минут. Можно перейти на другую страницу или остановить задание." : S.coverageText(batch.counts, steam.profile)
            color: steam.loadingGames || steam.confirmLoad ? Theme.text : Theme.muted
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            spacing: 6
            SteamButton {
                objectName: "steamPopulate"
                text: steam.loadingGames ? "Остановить" : steam.confirmLoad ? "Загрузить один раз" : "Загрузить игры"
                enabled: steam.loadingGames ? !steam.pending.job : !steam.busy
                variant: steam.confirmLoad || steam.checking && !steam.loadingGames ? "primary" : "normal"
                onClicked: {
                    if (steam.loadingGames) {
                        steam.ask("job", "job", {target: steam.tasks.id, options: {cancel: true}});
                    } else if (steam.confirmLoad) {
                        steam.confirmLoad = false;
                        steam.sync("populate");
                    } else
                        steam.confirmLoad = true;
                }
            }
            SteamButton {
                visible: steam.confirmLoad && !steam.loadingGames
                text: "Отмена"
                variant: "link"
                onClicked: steam.confirmLoad = false
            }
        }
    }
    SteamProgress {
        earned: batch.info?.processed
        total: batch.info?.total
    }
}
