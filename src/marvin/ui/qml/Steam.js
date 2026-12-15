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
function status(rows) {
    if (!rows?.length) return "Нет сведений"
    return rows.map(s => (reasons[s.reason] || states[s.state] || "Недоступно") +
        (s.retry_at ? " · повтор после " + stamp(s.retry_at) : s.observed_at ? " · " + stamp(s.observed_at) : "")).join("\n")
}
function source(rows) {
    return status(rows?.filter(s => s.state !== "fresh" && s.state !== "disabled"))
}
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
function tags(list) {
    let labels=[]
    for(const t of list || []) if(t.label && !t.label.startsWith("#") && !labels.includes(t.label)) labels.push(t.label)
    return labels.join(" · ")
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
function jobStatus(job) {
    const details=Object.values(job.current_sources || {}).filter(x=>x.state!=="fresh")
    return details.length ? status(details) : ({succeeded:"Данные обновлены",cancelled:"Проверка отменена",
        interrupted:"Задание прервано",failed:"Не удалось обновить источник"})[job.state] || "Проверяем источник…"
}
