.pragma library
var labels = {
    calendar: "Календарь", system: "Система", projects: "Проекты",
    edgpt: "Elite Dangerous", news: "Новости и интересы", tasks: "Задачи", recommendations: "Рекомендации"
}
var icons = {calendar:"clock",system:"cpu",projects:"folder",edgpt:"planet",news:"book-open",tasks:"list-checks",recommendations:"lightning"}
var levels = {info:"Сведения",warning:"Важно",critical:"Критично"}
function stamp(value) {
    return value ? new Date(value).toLocaleString(Qt.locale("ru_RU"), "dd MMM yyyy, HH:mm:ss") : "Время неизвестно"
}
