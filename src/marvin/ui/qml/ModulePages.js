.pragma library

// Presentation metadata only. Measurements and rows are supplied by the module.
function part(id, kind, title, options) { return Object.assign({id, kind, title}, options || {}); }
function table(id, title, columns, options) { return part(id, "table", title, Object.assign({columns}, options)); }
function kpi(id, title, icon) { return part(id, "kpi", title, {icon}); }
const system = [
    [[kpi("cpu", "Процессор", "cpu"), kpi("gpu", "Видеокарта", "graphics-card"), kpi("ram", "Оперативная память", "memory"), kpi("temperature", "Температура CPU", "thermometer")],
     [part("workstation","pairs","Рабочая станция",{labels:["Операционная система","Процессор","Видеокарта","Видеопамять","Оперативная память","Хранилище"]}),
      part("health","pairs","Состояние системы",{labels:["Время работы","Температура GPU","Сеть","Последнее сканирование"],callout:true})]],
    [[part("disks","drives","Накопители")], [part("storage","bars","Распределение места",{labels:["Приложения","Медиафайлы","Документы","Другие файлы","Система","Временные файлы"],actions:["Сканировать диск","Посмотреть план очистки"]})],
     [table("files","Файлы для проверки",["Файл / папка","Размер","Последнее изменение","Доступ"])]],
    [[table("processes","Процессы",["Процесс","CPU","Память","Категория",""],{search:"Поиск процесса",subtitle:"Завершение процесса может привести к потере несохранённых данных.",rowAction:"Завершить"})]],
    [[table("startup","Запускаются вместе с Windows",["Приложение","Издатель","Влияние","Состояние",""],{subtitle:"Изменение применяется при следующем входе в Windows.",rowAction:"Отключить"})]],
    [[table("services","Службы Windows",["Служба","Состояние","Тип запуска","Доступ",""],{search:"Поиск службы",rowAction:"Остановить"})],
     [table("scheduled","Планировщик задач",["Задача","Расписание","Следующий запуск","Состояние"])]],
    [[table("applications","Установленные приложения",["Приложение","Издатель","На диске","Установлено",""],{search:"Поиск приложения",rowAction:"Удалить",subtitle:"Удаление запускает штатный деинсталлятор приложения."})]],
    [[kpi("adapter","Подключение","plugs-connected"),kpi("speed","Скорость линии","gauge"),kpi("latency","Задержка","pulse")],
     [table("network","Сетевые интерфейсы",["Адаптер","Состояние","Локальный адрес","Тип"],{actions:["Проверить сеть"]})]],
    [[table("events","События Windows",["Время","Уровень","Источник","Сообщение"],{search:"Поиск события",filters:["Все уровни","Ошибки","Предупреждения","Информация"]})]]
];
const edgpt = [
    [[part("location","hero","Местоположение",{icon:"planet"})],
     [kpi("ship","Корабль","rocket-launch"),kpi("credits","Кредиты","coins"),kpi("fuel","Топливо","gas-pump"),kpi("missionsCount","Миссии","flag")],
     [part("lastSession","pairs","Последняя сессия",{stats:["Время в игре","Изменение кредитов","Систем посещено"],labels:["Начало","Собрано материалов","Выполнено миссий","Источник"]}),
      part("condition","bars","Состояние корабля",{labels:["Корпус","Щиты","Топливо"]})],
     [part("commander","coverage","Данные командира",{labels:["Флот","Инженеры","Материалы","Награды"]})]],
    [[part("loadout","hero","Корабль",{icon:"rocket-launch",stats:["Дальность прыжка","Щиты","Корпус","Грузовой отсек"]})],
     [table("modules","Основные модули",["Модуль","Класс","Модификация","Состояние"])],
     [table("fleet","Флот",["Корабль","Местоположение","Статус"]),table("cargo","Груз",["Товар","Количество","Тип"])]],
    [[table("materials","Материалы",["Материал","Категория","Класс","Запас","Заполненность"],{search:"Найти материал",filters:["Все","Сырьё","Промышленные","Закодированные"],subtitle:"Хранилище командира · последний журнал материалов"})]],
    [[part("missions","missions","Активные миссии",{icon:"crosshair"})]],
    [[kpi("playtime","В игре за 7 дней","timer"),kpi("balance","Изменение кредитов","coins"),kpi("visited","Систем посещено","planet")],
     [table("sessions","Сессии и изменения",["Сессия","Длительность","Кредиты","Материалы","Покрытие"],{actions:["Сравнить период"]})]],
    [[table("sources","Источники игры",["Источник","Последнее наблюдение","Данные","Состояние"],{subtitle:"Сборщик работает независимо от соединения с ChatGPT."})],
     [part("journal","journal","Журналы и импорт")]],
    [[part("notebook","notes","Личный справочник",{search:"Система, ресурс или текст записи",filters:["Записи","Архив"],actions:["Добавить"]})]]
];
function groups(module, tab) { return (module === "system" ? system : edgpt)[tab] || []; }
