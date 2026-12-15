.pragma library

var tabs = ["Обзор", "Библиотека", "Список желаемого", "Сессии", "Новости", "Находки Dot", "Настройки"]
var regions = ["KZ","DE","JP","US"]
var countries = ["Казахстан","Германия","Япония","США"]
var currencies = ["KZT","EUR","JPY","USD"]
var news = {announcement:"Объявление",patch:"Патч",update:"Обновление",dlc:"Дополнение",event:"Игровое событие"}
var states = {disabled:"Отключено",fresh:"Данные получены",stale:"Данные устарели",not_observed:"Нет наблюдений",
    privacy_limited:"Доступ ограничен настройками Steam",invalid_credentials:"Проверьте ключ Steam Web API",
    unverified:"Данные не подтверждены",offline:"Нет связи с источником",rate_limited:"Лимит запросов"}
var reasons = {missing_key:"Введите ключ Steam Web API",protected_key_unavailable:"Обновите сохранённый ключ",
    key_rejected:"Steam отклонил ключ",access_denied:"Steam ограничил доступ",host_backoff:"Ожидание разрешённого запроса",
    process_unconfirmed:"Откройте Steam и проверьте аккаунт и папки",ambiguous_empty_response:"Steam не подтвердил пустой список",
    partial_progress:"Каталог и личный прогресс расходятся",account_mismatch:"Ответ для другого аккаунта",
    restored:"После восстановления нужна проверка",currency_mismatch:"Валюта ответа не совпадает с регионом",
    schema_not_reported:"Steam не передал каталог достижений",key_changed:"Ожидаем проверку ключа"}
function stamp(v, format) {
    if (!v) return "Нет данных"
    return new Date(v).toLocaleString(Qt.locale("ru_RU"), format || "d MMM, HH:mm")
}
function status(rows, issuesOnly) {
    if (!rows?.length) return issuesOnly ? "" : "Нет сведений"
    return rows.filter(s => !issuesOnly || !["fresh","disabled"].includes(s.state)).map(s => {
        const partial = ["steam_news","steam_store"].includes(s.source) && s.state !== "fresh" &&
            rows.some(r => r.source === s.source && r.state === "fresh")
        const prefix = issuesOnly && s.source === "steam_store" ? "Витрина · " : ""
        const label = reasons[s.reason] || states[s.state] || "Недоступно"
        const message = !partial ? label : s.state === "not_observed" ? "Часть игр ещё не проверена" : "Для части игр · " + label
        return prefix + message + (s.retry_at ? " · повтор после " + stamp(s.retry_at) : s.observed_at ? " · " + stamp(s.observed_at) : "")
    }).join("\n")
}
function source(rows) { return status(rows, true) }
function time(sec) {
    if (sec == null) return "Нет данных"
    if (sec > 0 && sec < 60) return sec + " с"
    return (sec >= 3600 ? Math.floor(sec / 3600) + " ч " : "") + Math.floor(sec % 3600 / 60) + " мин"
}
function lifetime(m) {return m == null ? "Нет данных" : time(m*60)}
function amount(m) {return m.minor/Math.pow(10,m.scale)}
function money(m, rounded) {
    if (!m) return "Нет цены"
    const n=amount(m)
    return n.toLocaleString(Qt.locale("ru_RU"),"f",rounded || Math.floor(n)===n ? 0 : m.scale) + " " +
            ({KZT:"₸",RUB:"₽",EUR:"€",JPY:"¥",USD:"$"}[m.currency] || m.currency)
}
function estimate(game, fx, clock) {
    const m=game?.display_estimate?.amount
    return m && fx?.state==="available" && Date.parse(fx.quote.valid_until)>Math.max(clock,Date.now()) ? "≈ "+money(m,true) : ""
}
function title(metadata) { return metadata?.title?.value || (metadata?.app_id ? "Игра Steam · "+metadata.app_id : "Название недоступно") }
function labels(list) {
    let labels=[]
    for(const t of list || []) if(t.label && !t.label.startsWith("#") && !labels.includes(t.label)) labels.push(t.label)
    return labels
}
function tags(list) {
    return labels(list).join(" · ")
}
function priceLabel(g) {
    if(g?.price?.value) return money(g.price.value.current)
    return ({free:"Бесплатно",coming_soon:"Ожидается",unavailable:"Недоступно"})[g?.metadata?.availability?.value] || "Нет цены"
}
function period(days) {
    let now=new Date()
    let start=new Date(now)
    start.setUTCHours(0,0,0,0)
    start.setUTCDate(start.getUTCDate()-days+1)
    return {from:start.toISOString(),to:now.toISOString()}
}
function coverageText(c, p) {
    if (!c || c.total == null) return p.wishlist ? "Желаемое загружается по вашей команде." : "Ожидаем библиотеку Steam."
    const parts = []
    if (p.store) {
        parts.push("Карточки · " + c.cards + " из " + c.total)
        if (c.wishes != null) parts.push("Цены в желаемом · " + c.prices + " из " + c.wishes)
    } else parts.push("Витрина выключена. Для обложек и цен включите её в настройках.")
    if (c.owned != null) parts.push("Личный прогресс · " + c.progress + " из " + c.owned)
    return parts.join("     ")
}
function populationStatus(r) {
    if (r?.total == null) return "Ожидаем списки игр…"
    const parts = ["Обработано игр · " + r.processed + " из " + r.total, "Осталось · " + r.remaining]
    if (r.failed) parts.push("С ошибками · " + r.failed)
    if (r.deferred) parts.push("Отложено · " + r.deferred)
    const labels = {library:"Библиотека",wishlist:"Желаемое",store:"Витрина",schema:"Каталог достижений",progress:"Личный прогресс"}
    for (let k of Object.keys(r.issues || {})) parts.push((labels[k] || k) + " · ошибок " + r.issues[k])
    return parts.join("    ")
}
function jobStatus(job, source) {
    if (job.state === "succeeded") {
        if (job.population) {
            const partial = Object.keys(job.population.issues || {}).length > 0
            return (partial ? "Данные получены частично. " : "Проверка завершена. ") + populationStatus(job.population)
        }
        if (source === "wishlist") return "Состав желаемого обновлён. Карточки и цены загружаются отдельно."
        if (source === "library") return "Состав библиотеки обновлён. Данные игр загружаются отдельно."
    }
    const details=Object.values(job.current_sources || {}).filter(x=>x.state!=="fresh")
    return details.length ? status(details) : ({succeeded:"Данные обновлены",cancelled:"Проверка отменена",
        interrupted:"Задание прервано",failed:"Не удалось обновить источник"})[job.state] || "Проверяем источник…"
}
