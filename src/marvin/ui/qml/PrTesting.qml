import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "."

ApplicationWindow {
    id: win
    visible: true
    flags: Qt.Window
    width: 760
    height: 610
    minimumWidth: 540
    minimumHeight: 450
    color: Theme.bg
    title: "Marvin · Приёмка PR"
    property var selected: panel.builds[choice.currentIndex] || null
    property bool returning: false
    property bool browsing: false
    property string localResult: ""
    function summary() {
        localResult = selected ? panel.reviews.summary(choice.currentIndex) : ""
    }
    readonly property var protection: selected?.ownerReview || null
    onSelectedChanged: {
        verified.checked = false
        summary()
    }
    Connections {
        target: panel.reviews
        function onChanged() { win.summary() }
    }
    property string reportText: ""
    property string feedback: ""
    readonly property bool reviewing: !!panel.current && !browsing && !panel.ready
    readonly property bool catalog: !returning && !reportText && !panel.complete && !reviewing
    function top() { scroll.contentItem.contentY = 0 }
    function openReport(text) {
        feedback = ""
        reportText = text
        top()
        copyButton.forceActiveFocus()
    }
    function reveal(item) {
        const area = scroll.contentItem
        if (!item || !item.visible || !item.activeFocus) return
        let owner = item
        while (owner && owner !== area) owner = owner.parent
        if (!owner) return
        const y = item.mapToItem(area.contentItem, 0, 0).y
        if (y < area.contentY) area.contentY = Math.max(0, y - 6)
        else if (y + item.height > area.contentY + area.height)
            area.contentY = Math.min(y, y + item.height - area.height + 6)
    }
    function followFocus() { Qt.callLater(reveal, activeFocusItem) }
    onActiveFocusItemChanged: followFocus()
    Connections {
        target: scroll.contentItem
        function onContentHeightChanged() { win.followFocus() }
        function onHeightChanged() { win.followFocus() }
    }
    onReviewingChanged: top()
    onReturningChanged: top()
    readonly property bool launchFailed: panel.launchFailed
    onLaunchFailedChanged: {
        if (launchFailed) {
            reportText = ""
            returning = false
            top()
            if (visibility === Window.Minimized) showNormal()
        }
    }
    readonly property bool problem: !!panel.diagnostic
    onClosing: function(event) {
        panel.reviews.flush()
        if (panel.active) {
            event.accepted = false
            returning = false
            win.showMinimized()
        } else if (panel.canCancel) {
            panel.cancel()
        }
    }
    Connections {
        target: panel
        function onChanged() {
            if (!panel.current) win.browsing = false
            if (panel.busy) verified.checked = false
            if (panel.complete) {
                win.returning = false
                if (win.visibility === Window.Minimized) win.showNormal()
            }
        }
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: win.width < 630 ? 14 : 22
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Txt {
                Layout.fillWidth: true
                text: "Приёмка PR"
                strong: true; size: win.width < 650 ? 18 : 23; color: Theme.blue
            }
            MarvinButton {
                objectName: "browsePr"
                text: win.browsing ? "К проверке" : "Другие сборки"
                visible: !!panel.current && !win.returning && !panel.ready && !win.reportText
                enabled: !panel.busy
                onClicked: win.browsing = !win.browsing
            }
            MarvinButton {
                text: "Обновить сведения"; glyph: "arrows-clockwise"
                visible: !panel.complete && !win.returning && !panel.ready && !win.reportText
                enabled: !panel.busy
                onClicked: panel.refresh()
            }
        }
        Card {
            visible: !!panel.current
            Layout.fillWidth: true
            pad: 14; spacing: 6
            Txt { Layout.fillWidth: true; text: panel.current; strong: true; color: Theme.blue }
            Txt {
                Layout.fillWidth: true
                text: win.returning ? "Тест завершится. Marvin откроет исходный профиль. Изменения из копии не переносятся."
                      : "Закрытие окна свернёт приёмку. Тест продолжится. Обновления основной версии доступны после возврата."
                color: Theme.muted
            }
        }
        ScrollView {
            id: scroll
            objectName: "prScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: scroll.availableWidth - 10
                spacing: 12
                Card {
                    Layout.fillWidth: true
                    visible: !!win.reportText
                    Txt { text: "Отчёт для передачи Codex"; strong: true; size: 18 }
                    Txt {
                        Layout.fillWidth: true; color: Theme.muted
                        text: "Перед отправкой проверьте текст. Marvin ничего не отправляет автоматически."
                    }
                    ReviewText {
                        objectName: "reviewReportText"
                        Accessible.name: "Текст отчёта"
                        readOnly: true
                        text: win.reportText
                    }
                }
                Card {
                    visible: win.problem && !win.reportText
                    Layout.fillWidth: true
                    pad: 15; spacing: 8
                    border.color: Theme.danger
                    Txt {
                        Layout.fillWidth: true
                        text: panel.unconfirmed ? "Возврат пока не подтверждён"
                              : panel.launchFailed ? "Не удалось запустить сборку"
                              : panel.complete ? "Тест завершён" : "Не удалось подготовить сборку"
                        strong: true; size: 18; color: Theme.danger
                    }
                    Txt { Layout.fillWidth: true; text: panel.status; Accessible.role: Accessible.StaticText }
                    UpdateDiagnostic { report: panel.diagnostic; accessibleTitle: "Диагностика приёмки PR" }
                }
                PrReview {
                    visible: win.reviewing && !win.returning && !win.reportText
                    onOpenReport: body => win.openReport(body)
                }
                Choice {
                    objectName: "prChoice"
                    id: choice
                    Layout.fillWidth: true
                    visible: win.catalog && count > 0
                    Accessible.name: "Pull request или сохранённая сборка"
                    model: panel.builds.map(row => "#" + row.pr + (row.cached ? " · кеш " + row.build.revision.slice(0, 9) : "") + " · " + row.title)
                    enabled: !panel.busy && !panel.ready
                }
                Card {
                    visible: win.catalog && !!win.selected
                    Layout.fillWidth: true
                    pad: 16; spacing: 6
                    Txt { Layout.fillWidth: true; strong: true; size: 17; text: win.selected?.title || "" }
                    Txt {
                        Layout.fillWidth: true
                        visible: !!win.selected?.build
                        text: (win.selected?.build?.name || "").split("-Windows")[0].replace("Marvin-v", "")
                        color: Theme.blue
                    }
                    Txt { visible: !!win.selected?.head; Layout.fillWidth: true; text: "Head   " + (win.selected?.head || "—"); color: Theme.muted }
                    Txt { visible: !!win.selected?.head; Layout.fillWidth: true; text: "Merge   " + (win.selected?.merge || "—"); color: Theme.muted }
                    Txt {
                        Layout.fillWidth: true
                        objectName: "prBuildStatus"
                        text: win.protection && panel.ready ? "Допуск сборки · проверка подтверждена на один запуск"
                              : win.selected ? "Допуск сборки · " + win.selected.reason + (win.selected.build
                              ? (win.selected.build.revision === win.selected.head ? " · head · " : " · merge · ")
                              + Theme.observationTime(win.selected.build.date) : "") : ""
                        color: win.selected?.ready || panel.ready ? Theme.green : Theme.amber
                    }
                    Txt {
                        Layout.fillWidth: true
                        text: "Проверки слияния · " + (win.selected?.mergeStatus || "нет результата")
                        color: Theme.muted
                    }
                    MarvinButton {
                        visible: !!win.selected?.job
                        text: "Проверка сборки на GitHub"; variant: "link"; glyph: "arrow-square-out"
                        onClicked: Qt.openUrlExternally("https://github.com/Troyevv/Marvin/actions/runs/" + win.selected.run + "/job/" + win.selected.job)
                    }
                    Txt {
                        Layout.fillWidth: true
                        text: "Решение владельца · " + (win.localResult || "не принято")
                        strong: true; color: win.localResult === "Принято" && win.selected?.ready ? Theme.green : Theme.amber
                    }
                    MarvinButton {
                        text: "Изменения на GitHub"; variant: "link"; glyph: "arrow-square-out"
                        onClicked: Qt.openUrlExternally("https://github.com/Troyevv/Marvin/pull/" + win.selected.pr + "/files")
                    }
                }
                Card {
                    visible: win.catalog && !!win.protection && !panel.ready
                    Layout.fillWidth: true
                    pad: 16; spacing: 8
                    border.color: Theme.amber
                    Txt { text: "Независимая проверка"; strong: true; size: 17 }
                    Txt {
                        Layout.fillWidth: true
                        text: "Сверьте защищённые файлы и архив с результатом независимой проверки. Подтверждение действует на одну подготовку и запуск."
                    }
                    ReviewText {
                        objectName: "protectedChanges"
                        readOnly: true
                        Accessible.name: "Защищённые изменения и архив Actions"
                        text: win.protection ? win.protection.paths + "\nАрхив Actions · " + win.protection.artifact
                              + "\nSHA-256 · " + win.selected.build.checksum.slice(7)
                              + "\nОтпечаток проверки · " + win.protection.fingerprint : ""
                    }
                    MarvinButton {
                        text: "Сравнить ревизии на GitHub"; variant: "link"; glyph: "arrow-square-out"
                        onClicked: Qt.openUrlExternally(win.protection.url)
                    }
                    Txt {
                        visible: panel.active || panel.launchFailed
                        Layout.fillWidth: true
                        text: "Вернитесь в основную версию и заново откройте приёмку."
                        color: Theme.amber
                    }
                    RowLayout {
                        visible: !panel.active && !panel.launchFailed
                        enabled: !panel.busy
                        Layout.fillWidth: true
                        Switcher {
                            id: verified
                            objectName: "verifiedChanges"
                            label: "Независимая проверка пройдена"
                        }
                        Txt { Layout.fillWidth: true; text: verified.label }
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    visible: win.catalog && !!win.selected && !win.selected.historyOnly
                    text: "Сборка получит временную копию профиля с разрешениями. Dot Events и ручные запросы недоступны. Рабочие подписки могут истечь. Для запуска нужен актуальный допуск сборки."
                    color: Theme.muted
                }
                Card {
                    visible: win.catalog && !!win.selected && !win.selected.historyOnly
                    Layout.fillWidth: true
                    pad: 16; spacing: 8
                    Txt { Layout.fillWidth: true; text: "Что проверить"; strong: true; size: 17 }
                    Txt {
                        objectName: "prChecklistPreview"
                        Layout.fillWidth: true
                        text: !win.selected ? "" : !win.selected.checklist
                              ? "Для этой сборки нет сохранённого чек-листа."
                              : win.selected.checklist.length
                                ? "•  " + win.selected.checklist.join("\n•  ")
                                : "В описании PR нет пунктов для пользовательской приёмки."
                        color: win.selected?.checklist?.length ? Theme.text : Theme.muted
                    }
                }
                PrHistory {
                    number: win.reviewing ? panel.reviews.form.number || 0 : win.selected?.pr || 0
                    visible: number > 0 && !win.returning && !win.reportText && !panel.complete
                    onOpenReport: body => win.openReport(body)
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: !!win.reportText
            MarvinButton {
                id: copyButton
                objectName: "copyReview"
                text: "Скопировать отчёт"; variant: "primary"
                onClicked: win.feedback = panel.copyUpdateDiagnostic(win.reportText)
                           ? "Отчёт скопирован" : "Буфер недоступен. Выделите текст вручную."
            }
            MarvinButton {
                objectName: "closeReviewReport"
                text: "Закрыть отчёт"
                onClicked: { win.reportText = ""; win.top() }
            }
            Txt { Layout.fillWidth: true; text: win.feedback; color: Theme.blue }
        }
        RowLayout {
            Layout.fillWidth: true
            visible: !win.reportText && (panel.reviews.pendingSave || win.reviewing && !!panel.reviews.form.number)
            Txt {
                Layout.fillWidth: true; size: 14; Accessible.role: Accessible.StaticText
                text: panel.reviews.notice; color: panel.reviews.failed ? Theme.danger : Theme.muted
            }
            MarvinButton {
                visible: panel.reviews.failed
                text: "Повторить запись"; onClicked: panel.reviews.flush()
            }
        }
        Txt {
            Layout.fillWidth: true
            visible: !!panel.caution
            text: panel.caution; color: Theme.amber
        }
        Txt {
            Layout.fillWidth: true
            visible: !win.returning && (!win.problem || panel.busy) && !!panel.status && panel.status !== panel.current
            text: panel.status
            strong: panel.ready || panel.complete
            color: panel.ready || panel.complete && !panel.unconfirmed ? Theme.green : Theme.text
            Accessible.role: Accessible.StaticText
        }
        RowLayout {
            visible: panel.canCancel && panel.length > 0
            Layout.fillWidth: true
            Rectangle {
                Layout.fillWidth: true
                height: 6; radius: 3; color: Theme.raised
                Rectangle { height: parent.height; radius: 3; color: Theme.blue; width: panel.length ? parent.width * panel.downloaded / panel.length : 0 }
            }
            Txt { text: (panel.downloaded/1048576).toFixed(1) + " из " + (panel.length/1048576).toFixed(1) + " МиБ" }
        }
        Flow {
            visible: !win.reportText
            Layout.fillWidth: true
            Layout.preferredHeight: childrenRect.height
            spacing: 8
            MarvinButton {
                objectName: "confirmProtected"
                visible: win.catalog && !!win.protection && !panel.active && !panel.launchFailed && !panel.ready && !panel.canCancel
                enabled: verified.checked && !panel.busy
                text: "Подтвердить и подготовить сборку"
                variant: "primary"
                onClicked: panel.confirmReview(choice.currentIndex, win.protection.fingerprint)
            }
            MarvinButton {
                objectName: "confirmPr"
                visible: win.catalog && !panel.canCancel && !win.selected?.historyOnly && (!win.protection || panel.ready)
                enabled: (panel.ready || !!win.selected?.canLaunch) && !panel.busy
                variant: "primary"
                text: panel.ready ? "Запустить PR #" + win.selected?.pr
                      : "Подготовить сборку"
                onClicked: panel.ready ? panel.confirm() : panel.accept(choice.currentIndex)
            }
            MarvinButton {
                objectName: "cancelPr"
                visible: panel.canCancel || panel.ready && !panel.busy
                text: panel.canCancel ? "Отменить подготовку" : "Отменить запуск"
                onClicked: panel.cancel()
            }
            MarvinButton {
                objectName: "returnProduct"
                visible: !!panel.current && !panel.ready
                enabled: !panel.busy
                text: win.returning ? "Подтвердить возврат" : "Вернуться к основной версии…"
                variant: win.returning ? "primary" : "normal"
                onClicked: {
                    if (win.returning) {
                        win.returning = false
                        panel.restore()
                    } else win.returning = true
                }
            }
            MarvinButton {
                visible: win.returning
                text: "Продолжить тест"
                onClicked: win.returning = false
            }
            MarvinButton {
                visible: panel.unconfirmed
                enabled: !panel.busy
                text: "Проверить возврат через ярлык"
                variant: "primary"
                onClicked: panel.retryReturn()
            }
            MarvinButton {
                visible: panel.hasReport && !win.returning
                text: "Технический отчёт"
                onClicked: panel.report()
            }
            MarvinButton { visible: panel.complete || panel.launchFailed; text: "Закрыть"; onClicked: win.close() }
        }
    }
}
