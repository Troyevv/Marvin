import QtQuick
import QtQuick.Layouts
import "DotCategories.js" as Categories

ColumnLayout {
    id: connection
    required property var lease
    property string advice: {
        if (!lease) return "Состояние канала пока неизвестно."
        switch (lease.state) {
        case "pr_testing": return Categories.isolated + ". Вернитесь в рабочий Marvin для регистрации и отправки."
        case "challenge_failed": return Categories.verification(lease)
        case "permission_error": return "Откройте доступ Dot и проверьте разрешение этого канала в Gateway."
        case "waiting_approval": return "Сверьте предложенного получателя и подтвердите его на этом устройстве."
        case "approved": return "Если регистрация ещё не продолжилась, запросите её у получателя через существующую задачу."
        case "verifying": return "Marvin проверяет ответ предложенного получателя."
        case "expired": return Categories.expired
        case "unsubscribed": return "Получатель отменил подписку. Для повторного подключения потребуется ваше согласие."
        case "revoked": return "Согласие отозвано. Чтобы подключиться снова, запросите регистрацию существующей задачи и подтвердите адрес."
        case "restore_required":
            if (lease.approval_reason === "unreadable")
                return "Marvin не смог прочитать сохранённую подписку. Проверьте профиль Windows и повторите регистрацию существующей задачи."
            if (lease.approval_reason === "identity_changed")
                return "Сохранённая подписка относится к другому устройству или каналу. Запросите повторную регистрацию в существующей задаче и подтвердите получателя для этого устройства."
            if (lease.approval_reason === "grant_changed")
                return "Разрешение Gateway изменилось. Запросите повторную регистрацию и подтвердите получателя."
            return "Запросите повторную регистрацию существующей задачи и проверьте адрес получателя."
        case "delivery_error":
        case "external_error": return "Проверьте сеть и последний ответ получателя в журнале канала."
        case "idle": return "Ожидаем регистрации от получателя. Если задача уже есть, запросите подключение в её чате."
        default: return ""
        }
    }
    spacing: 5
    Txt { Layout.fillWidth: true; visible: text.length > 0; text: connection.advice; color: Theme.muted; size: 14 }
    Disclosure {
        Layout.fillWidth: true
        visible: connection.lease?.state !== "pr_testing"
        title: "Состояние канала и журнал"
        Pair { Layout.fillWidth: true; label: "Событие"; value: connection.lease?.event_name || "Нет сведений" }
        Pair { Layout.fillWidth: true; label: "Текущее право Gateway"; value: connection.lease?.catalog_available === true ? "Разрешено" : connection.lease?.catalog_available === false ? "Доступ закрыт" : "Нет сведений" }
        Pair { Layout.fillWidth: true; label: "Постоянное согласие"; value: connection.lease?.consent_saved ? "До отзыва" : "Не сохранено" }
        Pair { Layout.fillWidth: true; label: "Действующая подписка"; value: connection.lease?.subscribed === true ? "Есть" : connection.lease?.subscribed === false ? "Нет" : "Нет сведений" }
        Repeater {
            model: [["Первая регистрация", "registered_at"], ["Последнее продление", "last_renewed_at"], ["Конец аренды", "lease_expires_at"]]
            Pair {
                required property var modelData
                Layout.fillWidth: true; label: modelData[0]
                readonly property var stamp: connection.lease?.[modelData[1]]
                value: modelData[1] === "lease_expires_at" && connection.lease?.indefinite ? "До отзыва"
                       : stamp ? Categories.stamp(stamp * 1000) : "Нет отметки"
            }
        }
        Repeater {
            model: connection.lease?.registration || []
            Pair {
                required property var modelData
                Layout.fillWidth: true
                label: Qt.formatTime(new Date(modelData.at), "HH:mm:ss")
                value: [Categories.registration[modelData.stage] || modelData.stage, modelData.detail, modelData.attempt].filter(Boolean).join(" · ")
            }
        }
    }
}
