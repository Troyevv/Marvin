pragma Singleton
import QtQuick

QtObject {
    readonly property color bg: "#111214"
    readonly property color surface: "#191b20"
    readonly property color raised: "#22252c"
    readonly property color border: "#2b2e35"
    readonly property color text: "#e9ecf2"
    readonly property color muted: "#adb5c2"
    readonly property color blue: "#92aaff"
    readonly property color green: "#8dceb1"
    readonly property color amber: "#dfbb83"
    readonly property color danger: "#eea0ab"
    readonly property string family: Qt.platform.os === "windows" ? "Segoe UI" : "Liberation Sans"
    function metric(n) {
        return n === null || n === undefined ? "—" : Math.round(n).toString();
    }
    function diskSize(bytes) {
        if (bytes == null) return "—";
        const size = Math.round(bytes / 1073741824 * 10) / 10;
        return size.toLocaleString(Qt.locale("ru_RU"),"f",Number.isInteger(size) ? 0 : 1) + " ГБ";
    }
    function gb(n) {
        return n === null || n === undefined ? "—" : (n / 1073741824).toLocaleString(Qt.locale("ru_RU"), "f", 1);
    }
    function stamp(s) {
        return s ? new Date(s).toLocaleTimeString(Qt.locale("ru_RU"), "HH:mm:ss") : "—";
    }
    function channel(s) {
        return ({
                    connected: "Подключено",
                    recent_activity: "Есть обмен",
                    disconnected: "Отключено",
                    degraded: "Ошибка канала",
                    connecting: "Подключение…"
                })[s] || "Нет сведений";
    }
    function status(s) {
        return ({
                    running: "Выполняется",
                    queued: "В очереди",
                    approved: "Подтверждено",
                    awaiting_approval: "Ожидает решения",
                    succeeded: "Завершено",
                    failed: "Ошибка",
                    cancelled: "Отменено",
                    expired: "Срок истёк",
                    needs_review: "Нужна сверка",
                    partially_succeeded: "Частично выполнено",
                    interrupted: "Прервано",
                    displayed: "Показано",
                    dismissed: "Закрыто",
                    applied: "Проверено",
                    pending: "Ожидает",
                    not_applied: "Не изменено",
                    intent: "Проверяется",
                    observed_before: "Исходное значение",
                    observed_after: "Новое значение",
                    observed_other: "Цель изменилась",
                    ready: "Готов",
                    connected: "Подключён",
                    unknown: "Неизвестно",
                    stopped: "Остановлен",
                    not_ready: "Не готов",
                    unreachable: "Недоступен",
                    reachable: "Доступен",
                    healthy: "Доступен",
                    direct: "Напрямую"
                })[s] || s || "—";
    }
    function job(s) {
        return ({
                    backup: "Резервная копия",
                    verify_storage: "Проверка хранилищ",
                    operation: "Системная операция"
                })[s] || s;
    }
    function error(s) {
        return ({
                    permission_denied: "Доступ отозван или запрос отклонён.",
                    expired_plan: "Истёк срок согласия. Требуется новый план.",
                    stale_target: "Цель изменилась после подготовки плана.",
                    helper_unavailable: "Нативный исполнитель недоступен.",
                    needs_review: "Сверьте текущее состояние перед следующим изменением.",
                    conflict: "Состав плана изменился.",
                    cancelled: "Выполнение остановлено.",
                    FileNotFoundError: "Источник данных не найден.",
                    PermissionError: "Недостаточно прав для этой операции."
                })[s] || s || "";
    }
    function tone(s) {
        return ["succeeded", "displayed", "running", "applied"].includes(s) ? green : ["failed", "needs_review"].includes(
                                                                                  s) ? danger : amber;
    }
}
