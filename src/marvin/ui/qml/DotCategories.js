.pragma library
var labels = {
    calendar: "Календарь", system: "Система", projects: "Проекты",
    edgpt: "Elite Dangerous", news: "Новости и интересы", tasks: "Задачи", recommendations: "Рекомендации"
}
var icons = {calendar:"dot-calendar",system:"cpu",projects:"folder",edgpt:"planet",news:"book-open",tasks:"list-checks",recommendations:"lightning"}
var levels = {info:"Сведения",warning:"Важно",critical:"Критично"}
function stamp(value) {
    return value ? new Date(value).toLocaleString(Qt.locale("ru_RU"), "dd MMM yyyy, HH:mm:ss") : "Время неизвестно"
}
var freshness = {fresh:"Свежие данные", stale:"Устарело", unknown:"Время неизвестно"}
var colors = {calendar:"#ddb6e7",system:"#9ed2fc",projects:"#b5c5fc",edgpt:"#f5bd80",news:"#88d5cf",tasks:"#acd39b",recommendations:"#ecd196"}
