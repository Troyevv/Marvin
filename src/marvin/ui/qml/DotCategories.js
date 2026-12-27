.pragma library
var labels = {
    calendar: "Календарь", system: "Система", projects: "Проекты",
    edgpt: "Elite Dangerous", news: "Новости и интересы", tasks: "Задачи", recommendations: "Рекомендации"
}
// Steam belongs to editions, not the shared event and notification category list.
function label(category) { return category === "devices" ? "Мои устройства" : category === "steam" ? "Steam" : category === "server" ? "Сервер" : labels[category] }
var icons = {devices:"stack",server:"stack",steam:"media-games",calendar:"dot-calendar",system:"cpu",projects:"folder",edgpt:"planet",news:"book-open",tasks:"list-checks",recommendations:"lightning"}
var levels = {info:"Сведения",warning:"Важно",critical:"Критично"}
function stamp(value) {
    return value ? new Date(value).toLocaleString(Qt.locale("ru_RU"), "dd MMM yyyy, HH:mm:ss") : "Время неизвестно"
}
var freshness = {fresh:"Свежие данные", stale:"Устарело", unknown:"Время неизвестно"}
var colors = {devices:"#93ccfd",server:"#82d3bf",calendar:"#ddb6e7",system:"#9ed2fc",projects:"#b5c5fc",edgpt:"#f5bd80",news:"#88d5cf",tasks:"#acd39b",recommendations:"#ecd196"}

function deadline(card) {
    if (!card || !card.observed_at || card.source_deadline === null) return NaN
    const stated = Date.parse(card.observed_at) + (card.fresh_for_seconds ?? 3600) * 1000
    return card.source_deadline === undefined ? stated : Math.min(stated, card.source_deadline * 1000)
}
function observation(card, now) {
    if (!card) return "absent"
    if (card.availability === "unavailable") return "unavailable"
    if (card.availability === "last_known") return "stale"
    const until = deadline(card)
    return !Number.isFinite(until) ? "unknown" : now >= until ? "stale" : "fresh"
}
var observations = {absent:"Нет сведений", unavailable:"Источник недоступен", unknown:"Свежесть неизвестна",
                    stale:"Наблюдение устарело", fresh:"Наблюдение актуально"}

function approvalText(lease) {
    const reasons = {key_changed: "Ключ получателя изменился", lifetime: "Получатель запрашивает подписку без срока", new_receiver: "Новый получатель", receiver_changed: "Адрес получателя изменился",
        identity_changed: "Сохранённая подписка относится к другой идентичности устройства или канала",
        grant_changed: "Права изменились или сохранённое согласие требует обновления", expired: "Срок подписки истёк"}
    return (reasons[lease?.approval_reason] || "Подтвердите адрес") +
        (lease?.proposal_expires_at ? " · Подтверждение до " + new Date(lease.proposal_expires_at * 1000).toLocaleTimeString(Qt.locale("ru_RU"), "HH:mm:ss") : "")
}
var isolated = "Dot Events недоступен в PR Testing"
var expired = "Срок подписки истёк без продления. В чате существующей задачи Dot попросите повторить регистрацию этого события (events/subscribe). Подтвердите адрес в Marvin. Не создавайте вторую задачу."
function verification(lease) {
    return "Проверка получателя не пройдена. " + (lease?.subscribed ? "Прежняя подписка ещё действует. " : "") +
        "Проверьте журнал канала и попросите Dot повторить регистрацию в существующей задаче."
}
var subscriptionStates = {
    pr_testing: isolated, challenge_failed: "Ошибка проверки получателя",
    unsubscribed: "Получатель отменил подписку", idle: "Ожидается запрос регистрации", revoked: "Согласие отозвано", waiting_approval: "Ожидается локальное подтверждение",
    approved: "Получатель подтверждён · ожидаем регистрацию", verifying: "Проверяется обратное соединение",
    registered: "Подписка зарегистрирована", expired: "Срок подписки истёк", restore_required: "Требуется восстановление подписки",
    permission_error: "Нет доступа к событиям", delivery_error: "Ошибка доставки",
    external_error: "Получатель вернул ошибку"
}
var registration = {
    "delivery.http_status":"Доставка · HTTP-ответ получателя", "delivery.connection_error":"Ошибка соединения при доставке",
    "capability.advertised":"Marvin объявил поддержку событий",
    "events/list":"Получен events/list", "catalog.returned":"Каталог событий отправлен",
    "events/subscribe":"Получен events/subscribe", "events/unsubscribe":"Получен events/unsubscribe",
    "invalid.event_or_arguments":"Неизвестное событие или фильтры", "invalid.delivery":"Неизвестный способ доставки",
    "invalid.callback_url":"Недопустимый адрес HTTPS", "invalid.signing_key":"Неверный формат ключа",
    "invalid.lifetime":"Недопустимый срок подписки", "approval.requested":"Ожидается разрешение на устройстве",
    "approval.granted":"Адрес подтверждён на устройстве", "challenge.started":"Отправка проверочного запроса",
    "challenge.http_status":"HTTP-ответ получателя", "challenge.rejected":"Получатель не подтвердил проверку",
    "challenge.timeout":"Истёк срок проверки", "challenge.dns_error":"Ошибка разрешения адреса",
    "challenge.tls_error":"Ошибка защищённого соединения", "challenge.connection_error":"Соединение не установлено",
    "challenge.verified":"Получатель подтвердил проверку", "subscription.saved":"Подписка сохранена",
    "consent.saved":"Согласие сохранено до отзыва", "consent.unreadable":"Не удалось прочитать согласие",
    "approval.expired":"Срок предложения истёк", "approval.rejected":"Получатель отклонён",
    "subscription.resumed":"Сохранённая подписка восстановлена",
    "subscription.lifetime":"Запрошенный срок", "subscription.disconnected":"Причина прекращения подписки",
    "subscription.expired":"Срок аренды закончился",
    "subscription.refreshed":"Подписка продлена", "unsubscribe.complete":"Отписка обработана",
    "subscription.storage_error":"Не удалось сохранить подписку на устройстве",
    "rpc.error":"Регистрация завершилась ошибкой"
}

function steamState(source, now) {
    if (source?.deadline && now >= source.deadline * 1000 && source.state === "fresh") return "Пора обновить"
    return ({disabled:"Выключено в Dot",stopped:"Модуль выключен",disconnected:"Нет подключения",
        not_observed:"Ожидаем данные",unavailable:"Источник недоступен",permission_denied:"Нет прав чтения",
        partial:"Часть данных",fresh:"Данные актуальны",stale:"Данные устарели"})[source?.state] || "Нет наблюдений"
}
