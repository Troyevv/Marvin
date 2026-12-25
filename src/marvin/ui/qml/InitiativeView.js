.pragma library

var modes = [
    ["off", "Только ответы", "Отвечает, когда вы обращаетесь к Dot."],
    ["important", "Важные уведомления", "Сообщает о важных событиях в выбранных категориях."],
    ["active", "Активный помощник", "Замечает события и исследует разрешённые проекты."],
    ["companion", "Проактивный компаньон", "Также следит за развитием событий и предлагает продолжить обсуждение."]
]
var labels = {development:"Разработка", games:"Игры", system:"Система", news:"Новости", everyday:"Общение", calendar:"Календарь", tasks:"Задачи"}
var findingStates = {new:"Новая находка", deferred:"Отложена", awaiting_consent:"Ручной запуск", analyzing:"Исследуется", fixing:"Готовится исправление", pr_created:"PR создан", not_confirmed:"Не подтвердилась", failed:"Ошибка"}
var icons = {message:"chat-text", research:"magnifying-glass", finding:"magnifying-glass", codex:"codex-branch", event:"pulse", operation:"shield-check"}
var titles = {message:"Сообщение Dot", research:"Исследование", finding:"Находка", codex:"Задача Codex", event:"Событие", operation:"Операция"}

function operationTitle(op) {
    if (op.plan.action === "gaming_action")
        return op.plan.steps?.[0]?.caption || "Игровое действие · " + op.plan.game
    if (op.plan.action === "windows_command")
        return (op.plan.elevation ? "Администратор · " : "Команда · ") + op.plan.steps[0].shell
    if (op.plan.action === "application_lifecycle")
        return ({launch:"Запуск", close:"Закрытие", terminate:"Завершение", uninstall:"Удаление"})[op.plan.steps[0].method] + " · " + op.plan.steps[0].name
    if (op.plan.action === "file_changes")
        return op.plan.rollback_of ? "Восстановление файлов" : "Файловая операция"
    return (op.plan.rollback_of ? "Восстановление значения" : "Изменение значения") +
           (op.plan.scope === "user" ? " в реестре пользователя" : " в системном реестре")
}
var eventTitles = {
    "server.resources":"Сервер · Высокая нагрузка", "server.services":"Сервер · Сбой службы",
    "server.n8n":"Сервер · n8n не готов", "server.devices":"Сервер · Потеря связи с ПК",
    "steam.research_requested":"Поиск игр в Steam",
    "steam.discount_started":"Началась скидка", "steam.price_dropped":"Цена снизилась",
    "steam.wishlist_released":"Игра вышла", "steam.official_news_published":"Новость Steam",
    "system.resource_alert":"Нагрузка на компьютер", "system.process_growth":"Рост памяти процесса",
    "system.log_error_cluster":"Повторяющиеся ошибки Windows", "system.network_degraded":"Проблема локальной сети",
    "system.volume_space":"Свободное место на диске", "system.free_space_drop":"Резкое уменьшение свободного места",
    "system.folder_growth":"Рост папки", "system.disk_health_degraded":"Состояние диска ухудшилось",
    "system.file_analysis_completed":"Результат анализа файлов", "edgpt.session":"Начало игровой сессии",
    "edgpt.navigation_risk":"Топливо или корпус корабля", "edgpt.mission_attention":"Внимание к миссии",
    "edgpt.source_degraded":"Устаревшие данные игры", "core.component_failed":"Сбой компонента",
    "core.operation_needs_review":"Нужна сверка операции", "core.update_available":"Доступно обновление",
    "core.update_check_failed":"Не удалось проверить выпуски GitHub",
    "core.update_rollback":"Восстановлена предыдущая версия", "core.readiness_degraded":"Неполная готовность Marvin",
    "codex.task_completed":"Результат Codex"
}
var skipped = {category:"Режим или тема выключены", source:"Источник выключен", paused:"Инициатива на паузе",
    priority:"Только важные события", quiet:"Тихие часы", permission:"Нет доступа", receiver:"Нет получателя",
    cooldown:"Интервал повторов", expired:"Данные устарели", budget:"Бюджет исчерпан", interval:"Интервал между событиями"}
function rows(s, theme) {
    let out = []
    for (const m of s.messages || []) {
        const event = m.category.startsWith("initiative.") ? m.category.slice(11) : ""
        out.push({key:m.id, kind:"message", state:m.delivery, at:Date.parse(m.at)/1000, title:m.title,
                  status:theme.status(m.delivery), message:m.id, event:event})
    }
    const researchStates = {open:"В работе", no_finding:"Завершено без находки", saved:"Находка сохранена", duplicate:"Уже в очереди", known:"Совпадение найдено"}
    for (const r of s.research || [])
        out.push({key:r.id, kind:"research", state:r.state, at:r.created, title:r.repo, detail:labels[r.category],
                  status:r.state === "open" && r.expires <= Date.now()/1000 ? "Срок истёк" : researchStates[r.state], discovery:r.discovery_id})
    for (const f of s.discoveries?.items || [])
        out.push({key:f.id, kind:"finding", state:f.state, at:f.updated || f.created, title:f.hypothesis, detail:f.repo,
                  status:findingStates[f.state], discovery:f.id})
    for (const d of s.delegations || [])
        out.push({key:d.id, kind:"codex", state:d.state, at:d.finished || d.created, title:({explain_measurements:"Объяснение показателей", analyze_technical_event:"Анализ события", compare_observations:"Сравнение наблюдений"})[d.reason] || titles.codex,
                  status:theme.status(d.state), detail:[d.model, d.result, d.error && theme.error(d.error)].filter(Boolean).join("\n"), task:d.finished ? "" : d.id})
    for (const e of s.history || []) {
        if (e.message_id && out.some(r => r.message === e.message_id)) continue
        out.push({key:e.id, kind:"event", state:e.state, at:e.observed, title:eventTitles[e.kind] || labels[e.category] || titles.event,
                  detail:e.target || skipped[e.skip] || ({api_quota:"Квота GitHub API исчерпана", forbidden:"GitHub отказал в доступе (HTTP 403)",
                      rate_limited:"GitHub ограничил частоту запросов", http:"Ошибка HTTP при проверке",
                      connection:"Нет соединения с GitHub", metadata:"Не удалось проверить метаданные выпуска"})[e.check_reason] || "",
                  status:({source_expired_during_dwell:"Данные устарели за время выдержки",
                           source_expired_before_delivery:"Данные устарели до отправки",
                           delivery_window_closed:"Время на отправку истекло"})[e.expiry_reason] ||
                         ({waiting:"В ожидании",sending:"Отправка",delivered:e.investigated_at ? "Исследуется" : "Доставлено", suppressed:"Пропущено",rate_limited:"Ограничение частоты",answered:"Отчёт получен",superseded:"Состояние восстановилось",revoked:"Доступ отозван"})[e.state] || theme.status(e.state),
                  message:e.provider === "server" ? "" : e.message_id, event:e.provider !== "server" && e.message_id ? e.id : ""})
    }
    return out.sort((a,b) => b.at-a.at || a.key.localeCompare(b.key))
}

function latestReports(s, requests, theme) {
    const reports = []
    const linked = new Set()
    const findings = s.discoveries?.items || []
    for (const m of s.reports || []) {
        const event = (s.history || []).find(e => e.id === m.event_id || e.message_id === m.id)
        const finding = findings.find(f => f.id === m.discovery_id)
        if (finding) linked.add(finding.id)
        const request = (requests || []).find(r => "dot:"+r.id === m.id)
        reports.push({key:m.id, message:m.id, category:event?.category || finding?.category, at:Date.parse(m.at)/1000, title:m.title,
            detail:m.detail || request?.question || finding?.hypothesis || "",
            source:[event?.provider === "server" ? "Сервер" : event?.provider || finding?.repo || (request ? "Запрос Dot" : "Dot"),
                    (event?.executor_source || m.executor_source || "Dot") !== "Dot" ? (event?.executor_source || m.executor_source) : ""].filter(Boolean).join(" · "),
            status:theme.status(m.delivery), state:m.delivery})
    }
    for (const event of s.history || []) {
        if (event.briefing_id && !reports.some(r => r.message && r.message === event.message_id)) {
            reports.push({key:event.id, briefing:event.briefing_id, category:event.category, title:"Дополнение к брифингу",
                detail:labels[event.category] || event.kind, source:event.provider || "Dot",
                at:Date.parse(event.briefing_received)/1000 || event.observed, status:"Сохранено в брифинге",state:"stored"})
        }
    }
    for (const f of findings) {
        if (!linked.has(f.id))
            reports.push({key:f.id, discovery:f.id, category:f.category, title:f.hypothesis, detail:f.repo,
                source:labels[f.category] || f.category, status:findingStates[f.state], state:f.state, at:f.updated || f.created})
    }
    return reports.sort((a,b) => b.at-a.at || a.key.localeCompare(b.key)).slice(0,3)
}
function elapsed(seconds) {
    const total = Math.max(0, Math.floor(seconds))
    return total < 60 ? total + " с" : Math.floor(total/60) + " мин " + total%60 + " с"
}
function runningResearch(s,requests,now) {
    let running = []
    for (const r of s.research || [])
        if (r.state === "open" && r.expires > now) running.push({title:r.repo, since:r.created})
    for (const e of s.history || [])
        if (e.investigated_at && !e.message_id && ["sending","delivered"].includes(e.state) && e.reply_by > now)
            running.push({title:"Изучение события · " + (labels[e.category] || e.provider), since:e.investigated_at})
    for (const r of requests || [])
        if (r.state === "running" && r.started_at && r.expires > now) running.push({title:r.question,since:r.started_at})
    return running.sort((a,b)=>b.since-a.since)[0] || null
}
