import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: desk
    spacing: 18
    readonly property var targets: panel.desktopTargets
    readonly property var info: panel.desktopInfo
    readonly property var phases: ({"idle":"Ожидание запроса", "resolving":"Проверка цели",
                                    "consent":"Ожидание решения", "capturing":"Идёт захват",
                                    "delivering":"Передача снимка"})
    readonly property var outcomes: ({"prepared":"PNG подготовлен", "cancelled":"Запрос отменён",
                                      "permission_denied":"Доступ отклонён", "timeout":"Время истекло",
                                      "stale_target":"Цель изменилась", "unsupported":"Захват недоступен",
                                      "source_unavailable":"Источник недоступен", "busy":"Захват занят",
                                      "size_limit":"Превышен размер"})
    Card {
        Layout.fillWidth: true
        SectionTitle { Layout.fillWidth: true; title: "Снимок рабочего стола"; glyph: "camera" }
        Badge { text: desk.phases[desk.info.phase] || ""; ink: desk.info.phase === "idle" ? Theme.muted : Theme.amber }
        GrantRow { Layout.fillWidth: true; grantName: "desktop_metadata" }
        GrantRow { Layout.fillWidth: true; grantName: "desktop_capture" }
    }
    Card {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: "Допустимая цель"
            subtitle: "Ассистент выбирает цель запроса. Вы можете ограничить выбор одним окном или монитором."
            glyph: "crosshair"
        }
        Choice {
            Layout.fillWidth: true
            model: ["По запросу ассистента"].concat(desk.targets.map(t => t.label))
            readonly property int matchIndex: desk.targets.findIndex(t => t.id === panel.desktopFilter)
            currentIndex: panel.desktopFilter ? matchIndex + 1 : 0
            displayText: panel.desktopFilter && matchIndex < 0 ? "Выбранная цель недоступна" : currentText
            onActivated: i => panel.restrictDesktop(i ? desk.targets[i-1].id : "")
        }
        RowLayout {
            MarvinButton { text: "Обновить цели"; onClicked: panel.refreshDesktop() }
            MarvinButton { text: "Открыть тестовое окно"; onClicked: panel.showCaptureFixture() }
        }
    }
    Card {
        Layout.fillWidth: true
        SectionTitle {
            Layout.fillWidth: true
            title: "История запросов"
            subtitle: "Метаданные текущего сеанса. Изображения в историю не записываются."
            glyph: "clock"
        }
        Txt { visible: !(desk.info.history || []).length; text: "Запросов ещё не было"; color: Theme.muted }
        Repeater {
            model: desk.info.history || []
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: (modelData.target || "Запрос снимка") + " · " + modelData.requested_at
                value: (desk.outcomes[modelData.status] || modelData.status) + " · " + modelData.recipient + " · " + modelData.elapsed_ms + " мс"
            }
        }
    }
    Notice {
        Layout.fillWidth: true
        message: "Структура интерфейса, буфер обмена и управление вводом запланированы в R4."
    }
}
