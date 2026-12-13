import QtQuick
import QtQuick.Layouts

GridLayout {
    id: card
    objectName: "windowsUpdateCard"
    readonly property var update: panel.state.updates || ({})
    readonly property string phase: update.phase || "idle"
    readonly property string target: update.target || update.knownTarget || ""
    readonly property bool cached: !update.target && !!target
    readonly property bool prepared: phase === "ready"
    readonly property bool fetching: phase === "download"
    readonly property bool failed: phase === "error"
    readonly property bool busy: ["checking", "preflight", "download", "verify", "prepare", "install"].includes(phase)
    readonly property bool bytesVisible: fetching || (failed && update.failedPhase === "download")
    readonly property color accent: failed ? Theme.danger : prepared || phase === "current" ? Theme.green : Theme.blue
    readonly property var story: target ? update.offerStory : update.installedStory
    readonly property var description: ({
        checking: ["Проверяем выпуски", "Затем покажем доступную версию."],
        available: ["Доступно обновление", "Изучите изменения и скачайте пакет, когда удобно."],
        deferred: ["Установка отложена", "Вы можете вернуться к загрузке в любое время."],
        preflight: ["Проверяем место", "Затем начнётся загрузка пакета."],
        download: ["Скачиваем обновление", "Затем проверим подпись и файлы."],
        verify: ["Проверяем пакет", "Затем подготовим возможность локального возврата."],
        prepare: ["Готовим обновление", "Перед перезапуском попросим ваше подтверждение."],
        ready: ["Пакет проверен", "Для установки Marvin временно закроется. Перезапуск начнётся после вашего подтверждения."],
        install: ["Передаём установку", "Откроется окно установки."],
        current: ["Установлена актуальная версия", "Можно продолжать работу."],
        error: [update.failedPhase === "download" ? "Не удалось скачать пакет" :
                update.failedPhase === "verify" ? "Пакет отклонён" : "Обновление не завершено",
                "Текущая версия продолжает работу."]
    })[phase] || ["Проверка обновлений", "Marvin проверяет выбранный канал автоматически."]
    columns: width < 910 ? 1 : 2
    columnSpacing: 16; rowSpacing: 16
    function mib(n) { return ((n || 0) / 1048576).toLocaleString(Qt.locale("ru_RU"), 'f', 1) + " МиБ" }

    Card {
        Layout.fillWidth: true; Layout.preferredWidth: 710; Layout.alignment: Qt.AlignTop
        pad: width < 480 ? 14 : 18; spacing: 15
        RowLayout {
            Layout.fillWidth: true
            SectionTitle { Layout.fillWidth: true; title: "Обновления"; titleSize: 22 }
            Txt { visible: parent.width >= 435; text: "Канал"; color: Theme.muted }
            Choice {
                objectName: "updateChannel"
                Accessible.name: "Канал обновлений"
                enabled: !card.busy && !card.prepared
                model: ["Stable", "Preview"]
                currentIndex: card.update.channel === "Preview" ? 1 : 0
                onActivated: index => panel.updateAction("channel", model[index])
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 14
            Column {
                spacing: 4
                Txt { text: "Установлено"; color: Theme.muted; size: 14 }
                Txt { objectName: "updateCurrent"; text: card.update.current || marvinVersion; strong: true; size: 17 }
            }
            Txt { visible: !!card.target && parent.width > 410; text: "→"; color: Theme.muted; height: 45; size: 19 }
            Column {
                visible: !!card.target; spacing: 4
                Txt { text: card.cached ? "По последней проверке" : "Целевая версия"; color: Theme.muted; size: 14 }
                Txt { objectName: "updateTarget"; text: card.target; strong: true; size: 17 }
            }
            Badge { text: card.update.channel || "Stable"; ink: Theme.text }
        }
        Rectangle {
            Layout.fillWidth: true
            color: Theme.raised; radius: 8
            implicitHeight: status.implicitHeight + 28
            Rectangle { width: 4; height: parent.height; radius: 2; color: card.accent }
            ColumnLayout {
                id: status
                x: 18; y: 14; width: parent.width - 36; spacing: 10
                GridLayout {
                    Layout.fillWidth: true
                    columns: width < 410 ? 1 : 2
                    Txt { Layout.fillWidth: true; text: card.description[0]; strong: true; size: 23; color: card.accent }
                    Txt {
                        id: elapsed
                        objectName: "updateElapsed"
                        visible: card.busy && !!card.update.since && card.phase !== "install"
                        property int seconds: 0
                        text: "На этапе " + seconds + " с"; color: Theme.muted; size: 14
                        function refresh() { seconds = panel.updateElapsed(card.update.since || 0) }
                        Timer {
                            running: elapsed.visible && shell.visible
                            interval: 500; repeat: true; triggeredOnStart: true
                            onTriggered: elapsed.refresh()
                        }
                        Connections { target: card; function onUpdateChanged() { if (elapsed.visible) elapsed.refresh() } }
                    }
                }
                Txt {
                    Layout.fillWidth: true; size: 16
                    text: card.update.message || ""
                    visible: !!text && text !== card.description[0]
                }
                Bar {
                    Layout.fillWidth: true; implicitHeight: 9
                    visible: card.bytesVisible && card.update.total > 0
                    value: card.update.total > 0 ? 100 * (card.update.received || 0) / card.update.total : 0
                }
                Txt {
                    objectName: "downloadBytes"
                    visible: card.bytesVisible; Layout.fillWidth: true
                    text: card.mib(card.update.received) + (card.update.total > 0 ? " из " + card.mib(card.update.total) : " получено")
                    Accessible.name: (card.update.received || 0) + " байт" + (card.update.total > 0 ? " из " + card.update.total : "")
                }
                Txt { Layout.fillWidth: true; text: card.description[1]; color: Theme.muted }
            }
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            MarvinButton {
                visible: !!card.update.consent && !card.busy && !card.prepared
                variant: "primary"; objectName: "confirmMarvinUpdate"
                text: card.failed ? "Повторить загрузку" : "Скачать и подготовить"
                onClicked: panel.updateAction("install", card.update.consent)
            }
            MarvinButton {
                visible: card.prepared; objectName: "restartPreparedUpdate"; variant: "primary"
                text: "Перезапустить и установить"
                onClicked: panel.updateAction("restart", card.update.consent)
            }
            MarvinButton {
                objectName: "postponeUpdate"
                visible: card.phase === "available" || (card.prepared && !!card.update.readyPrompt)
                text: "Позже"
                onClicked: panel.updateAction("later", card.target)
            }
            MarvinButton {
                visible: !card.busy; objectName: "checkMarvinUpdate"; text: "Проверить"
                onClicked: panel.updateAction("check", "")
            }
            MarvinButton {
                objectName: "cancelMarvinUpdate"
                visible: card.fetching || card.prepared
                text: card.fetching ? "Отменить загрузку" : "Отменить подготовленное"
                onClicked: panel.updateAction("cancel", "")
            }
        }
        MarvinButton {
            id: transferDetails
            visible: card.fetching || card.phase === "verify" || card.phase === "prepare"
            variant: "link"; checkable: true
            text: checked ? "Скрыть сведения" : "Технические сведения"
            onVisibleChanged: if (!visible) checked = false
        }
        Txt {
            Layout.fillWidth: true; visible: transferDetails.visible && transferDetails.checked
            text: "Получено " + (card.update.received || 0) + " байт"
                  + (card.update.total > 0 ? " · Подписанный размер " + card.update.total + " байт" : "")
            color: Theme.muted
        }
        UpdateDiagnostic { visible: !!card.update.diagnostic; report: card.update.diagnostic || "" }
        Txt {
            visible: !!card.update.checked; Layout.fillWidth: true
            text: "Последняя проверка · " + (card.update.checked || ""); color: Theme.muted; size: 13
        }
        MarvinButton {
            objectName: "openUpdateResult"
            visible: !!card.update.result
            text: "Результат установки"
            onClicked: shell.showUpdateResult()
        }
    }
    Card {
        Layout.fillWidth: true; Layout.preferredWidth: 430; Layout.alignment: Qt.AlignTop
        Txt { Layout.fillWidth: true; text: card.target ? "Изменения в " + card.target : "История версий"; strong: true; size: 20 }
        Repeater {
            model: (card.story?.rows || []).slice(0, 2)
            RowLayout {
                required property var modelData
                Layout.fillWidth: true; spacing: 10
                Txt { Layout.alignment: Qt.AlignTop; text: "•"; color: modelData.urgent ? Theme.amber : Theme.blue; strong: true }
                Txt { Layout.fillWidth: true; text: modelData.title || modelData.message || ""; size: 16 }
            }
        }
        Txt {
            Layout.fillWidth: true; visible: !!text; color: Theme.amber; size: 14
            text: (card.target ? card.update.offerNotice : card.update.installedNotice) || ""
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            MarvinButton {
                visible: !!card.target; objectName: "openOfferHistory"
                text: "Посмотреть изменения"; glyph: "list-checks"
                onClicked: shell.showChanges("offer")
            }
            MarvinButton {
                objectName: "openInstalledHistory"; variant: "link"; text: "История версий"; glyph: "clock"
                onClicked: shell.showChanges("installed")
            }
        }
    }
}
