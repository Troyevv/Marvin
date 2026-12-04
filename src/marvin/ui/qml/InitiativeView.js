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
    if (op.plan.action === "application_lifecycle")
        return ({launch:"Запуск", close:"Закрытие", terminate:"Завершение", uninstall:"Удаление"})[op.plan.steps[0].method] + " · " + op.plan.steps[0].name
    if (op.plan.action === "file_changes")
        return op.plan.rollback_of ? "Восстановление файлов" : "Файловая операция"
    return (op.plan.rollback_of ? "Восстановление значения" : "Изменение значения") +
           (op.plan.scope === "user" ? " в реестре пользователя" : " в системном реестре")
}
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
        out.push({key:e.id, kind:"event", state:e.state, at:e.observed, title:labels[e.category] || titles.event,
                  status:({waiting:"В ожидании",sending:"Отправка",delivered:"Доставлено"})[e.state] || theme.status(e.state),
                  message:e.message_id, event:e.message_id ? e.id : ""})
    }
    return out.sort((a,b) => b.at-a.at || a.key.localeCompare(b.key))
}
