pragma Singleton
import QtQuick

QtObject {
    readonly property string profile: panel.preferences.assistant || "marvin"
    readonly property bool warm: profile === "covas"
    readonly property color bg: warm ? "#15120f" : "#0c121a"
    readonly property color surface: warm ? "#201c18" : "#151e29"
    readonly property color raised: warm ? "#332b22" : "#222e3e"
    readonly property color border: warm ? "#443a30" : "#304154"
    readonly property color text: "#e9ecf2"
    readonly property color muted: "#b4bfce"
    readonly property color blue: warm ? "#ffb55e" : "#a6d4ff"
    readonly property color selected: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .12))
    readonly property color hover: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .18))
    readonly property color pressed: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .25))
    readonly property color highlight: Qt.tint(surface, Qt.rgba(blue.r, blue.g, blue.b, .42))
    readonly property color green: "#8dceb1"
    readonly property color amber: "#dfbb83"
    readonly property color danger: "#eea0ab"
    readonly property string family: Qt.platform.os === "windows" ? "Segoe UI" : "Liberation Sans"
    readonly property int micro: 130
    readonly property int transition: 200
    readonly property int easing: Easing.OutCubic
    function motion(item, major) {
        return panel.preferences.animations && item.visible && item.Window.window?.visible && item.Window.window.visibility !== Window.Minimized ? (major ? transition : micro) : 0;
    }
    function observationTime(value) {
        if (!value) return "—";
        const d = new Date(value);
        return d.toDateString() === new Date().toDateString()
            ? d.toLocaleTimeString(Qt.locale("ru_RU"), "HH:mm:ss")
            : d.toLocaleString(Qt.locale("ru_RU"), "dd.MM.yy HH:mm:ss");
    }
    function outcome(s) {
        return ({received:"Получен", succeeded:"Выполнен", failed:"Ошибка инструмента",permission_denied:"Доступ закрыт"})[s] || (s ? error(s) : "—");
    }
    function metric(n) {
        return n === null || n === undefined ? "—" : Math.round(n).toString();
    }
    function diskInk(used) { return used>=95 ? danger : used>=85 ? amber : blue }
    function diskWarning(used) { return used>=95 ? "Критически мало места" : used>=85 ? "Мало свободного места" : "" }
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
    readonly property var moduleStyles: ({
        system: {ink: "#8ccaff", instrument: "hardware"},
        edgpt: {ink: "#efb369", instrument: "navigation"},
        codex: {ink: warm ? blue : "#80d5c5", instrument: "codex"},
        desktop: {ink: "#c2a9ff", instrument: "display"}
    })
    function moduleStyle(name) {
        return moduleStyles[name] || {ink: blue, instrument: ""};
    }
    function channel(s) {
        return ({
                    unconfigured: "Подключение не настроено",
                    retrying: "Переподключение",
                    connected: "Транспорт готов",
                    recent_activity: "Обращение подтверждено",
                    disconnected: "Туннель отключён",
                    degraded: "Ошибка канала",
                    connecting: "Подключение…"
                })[s] || "Нет сведений";
    }
    function status(s) {
        return ({
                    running: "Выполняется",
                    queued: "В очереди",
                    approved: "Подтверждено",
                    delivered: "Доставлено", answered: "Ответ получен", preparing: "Подготовка",
                    rate_limited: "Лимит доставки", revoked: "Доступ отозван", superseded: "Состояние изменилось",
                    awaiting_approval: "Ожидает решения",
                    waiting_registration: "Ожидает регистрации получателя",
                    waiting_permission: "Требуется разрешение на события",
                    succeeded: "Завершено",
                    failed: "Ошибка",
                    cancelled: "Отменено",
                    expired: "Срок истёк",
                    needs_review: "Нужна сверка",
                    partially_succeeded: "Частично выполнено",
                    interrupted: "Прервано",
                    displayed: "Показано",
                    dismissed: "Закрыто",
                    stored: "Сохранено в истории",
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
    function job(s, category) {
        if (s === "system_diagnostics") {
            return ({hardware:"Диагностика оборудования",resources:"Анализ загрузки компьютера",gpu:"Диагностика GPU",
                     storage:"Анализ накопителей",temperatures:"Проверка температур",processes:"Анализ процессов",
                     applications:"Проверка приложений",services:"Проверка служб",scheduler:"Проверка планировщика",
                     adapters:"Проверка сетевых адаптеров",connections:"Проверка соединений",
                     reachability:"Проверка доступности сети",events:"Анализ журнала Windows"})[category] || "Диагностика Windows"
        }
        return ({
                    codex: "Анализ Codex",
                    backup: "Резервная копия",
                    system_file_analysis: "Анализ файлов",
                    system_disk_scan: "Прежний анализ файлов",
                    edgpt_import: "Импорт журналов Elite Dangerous",
                    verify_storage: "Проверка хранилищ",
                    operation: "Системная операция"
                })[s] || "Фоновая задача";
    }
    function error(s) {
        return ({
                    permission_denied: "Доступ отозван или запрос отклонён.",
                    ordinary_token_required: "Запустите Marvin без повышения прав для файловой аналитики.",
                    memory_pressure: "Анализ остановлен из-за нехватки свободной памяти.",
                    namespace_pending: "Проверяем изменения в выбранной области. Результаты появятся после проверки.",
                    visibility_changed: "Область изменилась во время чтения. Проверяем результаты заново.",
                    directory_not_observed: "Этот каталог не попал в снимок. Вернитесь к родительской папке или повторите анализ.",
                    snapshot_expired: "Результаты сеанса освобождены. Запустите анализ снова.",
                    snapshot_revision_changed: "Результаты изменились. Откройте первую страницу.",
                    snapshot_visibility_unavailable: "Не удалось подтвердить доступ к области. Повторите анализ.",
                    analysis_incomplete: "Дождитесь завершения анализа.",
                    analysis_busy: "Анализ ещё выполняется.",
                    resource_limit: "Для анализа недостаточно свободных ресурсов.",
                    local_action_required: "Проверьте окно приложения или установщика. Может потребоваться локальное действие.",
                    verification_timeout: "Время проверки истекло. Сверьте результат в Windows перед новым запросом.",
                    restart_required: "Windows Installer запросил перезагрузку. Проверьте состояние программы локально.",
                    unsupported: "Провайдер недоступен для этой цели.",
                    source_unavailable: "Не удалось получить данные источника.",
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
    function stateInk(s) {
        if (["failed","error","challenge_failed","delivery_error","external_error"].includes(s)) return danger
        if (["awaiting_approval","needs_review","awaiting_consent","interrupted"].includes(s)) return amber
        if (["new","open","running","analyzing","fixing","sending"].includes(s)) return blue
        if (["registered","succeeded","answered","delivered","saved","pr_created"].includes(s)) return green
        return muted
    }
    function tone(s) {
        return ["succeeded", "displayed", "running", "applied"].includes(s) ? green : ["failed", "needs_review"].includes(
                                                                                  s) ? danger : amber;
    }
}
