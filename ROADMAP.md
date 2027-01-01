# Дорожная карта Marvin v1

Общий трекер: [Marvin v1.0 — #1](https://github.com/Troyevv/Marvin/issues/1). Нормативная база: [ТЗ](docs/SPEC_V1.md), [EDGPT](docs/EDGPT_DATA.md), [Windows/Desktop](docs/WINDOWS_DESKTOP.md), [приёмка](docs/ACCEPTANCE.md).

## Marvin Ecosystem — домашние устройства

Подробный [план Ecosystem E0–E8](docs/integration/Marvin-Ecosystem.md) объединяет существующие задачи R7 [#34](https://github.com/Troyevv/Marvin/issues/34), R8 [#35](https://github.com/Troyevv/Marvin/issues/35) и R9 [#36](https://github.com/Troyevv/Marvin/issues/36). Marvin Server на Beelink — центр семейных профилей, общих и личных устройств, межустройственной телеметрии, адресного MCP и Dot. Первая поставка предполагает серверную основу и простое сопряжение Windows; далее нативный клиент Android для смартфона, планшета и TV, интеграция с общим брифингом и инициативой, голос и сквозная приёмка. Начат этап E0 — аудит базовой ревизии и подготовка стенда. Номера существующих работ и условия приёмки v1 сохраняются.

**Обязательный план v1 включает 18 задач с учётом R1.8. Владелец принял общую сборку R1.8 на Windows.** Номер R обозначает устойчивый идентификатор работы, а номер GitHub — конкретную issue. Не переиспользовать один R-номер для другой механики.

[Marvin Media #224](https://github.com/Troyevv/Marvin/issues/224) · реализация слита в main с [#225](https://github.com/Troyevv/Marvin/pull/225). Статус Windows-поставки указан в [README](README.md#статус-поставки). [Макеты и сравнение](docs/design/media/README.md) · [приёмка](docs/integration/Media.md).

## Marvin Gaming

**X4 R1.2 · [управляемые доставки](docs/integration/Marvin-Gaming/X4.md#снабжение-своих-станций)** · [#327](https://github.com/Troyevv/Marvin/pull/327) поверх #324. Очередь заданий по приоритету, запас станции или дефицит модуля, распределение между перевозчиками, отслеживание реальных приказов и изменений груза. Управление общей очередью и просмотр истории доступны через MCP, в том числе из ChatGPT, Sol и Dot. Мод 1.15 читает исследования и стройки по запросу, отдельно показывает строительный бюджет, материалы и причины ожидания. Доставки доступны только на обычный склад. После обрыва связи Marvin сверяет рейсы с X4, после перезапуска или смены сеанса ждёт решения владельца о продолжении. Подтверждения погрузки и выгрузки раздельные, ожидающее можно отозвать. Рыночные сделки остаются закрыты.

[X4 R1.1 · стабилизация и управление флотом](docs/integration/Marvin-Gaming/X4-R11.md) · [#324](https://github.com/Troyevv/Marvin/pull/324). Владелец завершил приёмку на текущем результате. В 1.13 подтверждены состав двух флотов, квитанция при автоматическом взлёте и метка приказа. Прибытие корабля не подтверждено.

[#303 · X4](docs/integration/Marvin-Gaming/X4.md) на базе #300. В #304 после отказа на acceptance.1055 владелец [принял базовое управление в acceptance.1069](https://github.com/Troyevv/Marvin/issues/303#issuecomment-7920723865). В реальной кампании через ChatGPT подтверждены телеметрия, остановка и возобновление производства, исполнение перелёта, локальные решения и квитанции. Стыковка вернула x4_refused (#315). Остаются четыре типа приказов и внутреннее снабжение (#318), полнота данных, Alt+Tab и производительность (#320), обновление, восстановление, Sol и Dot (#321). Рыночные сделки заблокированы до доказательства гарантии цены и отдельного решения (#322). Полный объём первого релиза и ограничения PR Testing сохраняются.

[Универсальная платформа #299](https://github.com/Troyevv/Marvin/issues/299) · пакеты A–F в одной проверочной ветке. [Контракты, матрица и открытые проверки](docs/integration/Marvin-Gaming/PLATFORM.md). Подключения определяются доступными интерфейсами игр. В ветке проверяются несколько потоков на подключение, предметные схемы и действия адаптеров, рынок и матчи WvW Guild Wars 2. Проверка на профиле владельца, независимом удалённом хосте и решение о слиянии остаются открытыми.

[#267](https://github.com/Troyevv/Marvin/issues/267) · Общая инфраструктура и X4 из #288 и шесть игр Paradox из #294 вошли в main. #269 исключён из активного плана. Нативный игровой ассистент [#271](https://github.com/Troyevv/Marvin/issues/271) с Codex Sol и Dot проходит [приёмку G11](docs/ACCEPTANCE.md#игровой-ассистент--g11).

### XCOM 2 WotC · Global Resistance

**Экспериментальный вертикальный срез [#306](https://github.com/Troyevv/Marvin/issues/306) · [PR #309](https://github.com/Troyevv/Marvin/pull/309).** Владелец принял основную механику на Windows. В двух штатных регионах война идёт самостоятельно. XCOM может вмешаться в текущий бой, ополченцами управляет ИИ игры, последствия возвращаются в стратегию. [Нативная проверка #307](native/xcom2-global-resistance/Story-Regression-307.md) · [наблюдение через Gaming #308](https://github.com/Troyevv/Marvin/issues/308) · [архитектура](docs/integration/Marvin-Gaming/Global-Resistance.md).

За границами приёмки остаются три непроверенных сценария — [ускорение «Аватара» после вылета #316](https://github.com/Troyevv/Marvin/issues/316), [совместимость с Expanded Campaign #317](https://github.com/Troyevv/Marvin/issues/317) и [поздняя кампания WotC #319](https://github.com/Troyevv/Marvin/issues/319). Для точного восстановления времени рекомендуется ставить геосферу на паузу перед сохранением. [Сравнение с контрольной копией](native/xcom2-global-resistance/Save-Regression-307.md).

**Предложение следующего этапа — история службы ополченцев.** В тех же двух регионах связывать автономные операции и вылеты XCOM с судьбой конкретного бойца. Сохранять в игре краткую историю участия, ранений и возвращения в строй. Показывать её через существующий доступ Gaming только на чтение. Критерий готовности — после двух боёв и загрузки сейва один и тот же боец сохраняет личность, опыт и историю без повторных записей, а пополнение не наследует биографию погибшего. Рекрутирование в XCOM и расширение карты оставить на последующие этапы. Решение о начале работы за владельцем.

## Stabilization — надёжность поставленных функций

**Текущий приоритет с 4 декабря 2026 года.** До выхода из этапа действует порядок ниже. Разработка новых игровых модулей, внешних интеграций и расширений возобновляется после решения владельца по итогам стабилизации. Ранее заведённые задачи и зависимости сохраняются. Этап ограничен существующими Core, Dot, System, Codex и Desktop. Для EDGPT проверяется только регрессия от изменений общей инфраструктуры. Контракты должны оставаться совместимыми с архитектурой [#75](https://github.com/Troyevv/Marvin/issues/75); поставка нового менеджера модулей не входит в предварительные условия этапа.

[Исходный аудит](docs/stabilization/Marvin-audit-2026-12-04.md) · [Матрица 27 замечаний](docs/stabilization/matrix.md) · [Порядок работ и протокол приёмки](docs/stabilization/README.md) · [Итоговая приёмка #15](https://github.com/Troyevv/Marvin/issues/15)

| Очередь | Результат | Ответственные задачи и параллельная работа |
|---|---|---|
| 1 | Права, временная приостановка, явный отзыв, сохранение уже принятых операций | [#96](https://github.com/Troyevv/Marvin/issues/96) закрепляет общий контракт. Dot, System и Codex могут параллельно готовить воспроизведения в своих модулях. Одна задача владеет общей реализацией политики. |
| 2 | Исправны все три канала Dot, анализ файлов по запросу быстро выдаёт доступную часть диска при явном покрытии, результат принятого запроса Codex сохранён, отказ модуля изолирован, готовность после обновления измерена | [#88](https://github.com/Troyevv/Marvin/issues/88), [#95](https://github.com/Troyevv/Marvin/issues/95), [#99](https://github.com/Troyevv/Marvin/issues/99) и [#97](https://github.com/Troyevv/Marvin/issues/97) развиваются параллельно в своих областях. Изменения общего диспетчера, границы прав и формата готовности интегрируются согласованно. |
| 3 | Фоновые настройки System соблюдаются, источник и время измерений ясны, Desktop честно показывает частичные результаты, история и размеры проверяемы | [#98](https://github.com/Troyevv/Marvin/issues/98), [#87](https://github.com/Troyevv/Marvin/issues/87), [#100](https://github.com/Troyevv/Marvin/issues/100), [#101](https://github.com/Troyevv/Marvin/issues/101). CPU/PawnIO и SSD требуют самостоятельных доказательств. [#102](https://github.com/Troyevv/Marvin/issues/102) измеряет и сокращает критический путь CI параллельно, сохраняя обязательные проверки. |
| 4 | При первом открытии модуль ведёт к первой успешной операции, после рестарта или паузы возвращает пользователя к работе | [#94](https://github.com/Troyevv/Marvin/issues/94) использует фактическую готовность из очередей 1–3; проектирование и сценарии можно подготовить заранее. |
| 5 | Полученный брифинг объясняет существенные изменения с проверяемым временем, источником и действием | [#93](https://github.com/Troyevv/Marvin/issues/93) проверяется на реальной доставке после [#88](https://github.com/Troyevv/Marvin/issues/88) и с согласованными данными System. Исправления прав и доставки учитываются у их владельцев. |
| 6 | Общая пользовательская приёмка и семь дней эксплуатации принятого набора исправлений | [#15](https://github.com/Troyevv/Marvin/issues/15). Все P0/P1 исправлены и приняты, каждому оставшемуся P2/P3 дано явное решение владельца. Подтверждены четыре основных модуля, три реальные доставки Dot, согласованная производительность System, сохранность принятых результатов Codex и отсутствие регрессий EDGPT. Семь последовательных дней повседневного использования проходят без разработки новых возможностей. |

## Этапы

**EDGPT/COVAS, этап 1.1.** Живая приёмка HUD и Command по #115 пройдена, [PR #125 слит](https://github.com/Troyevv/Marvin/pull/125). В покое HUD и подсказка скрываются. Настраиваемый Ctrl+F10 открывает Command независимо от таймера HUD. [Протокол #115](docs/integration/COVAS-115.md) · [Подтверждение владельца](https://github.com/Troyevv/Marvin/pull/125#issuecomment-7646320635)

| Этап | Содержание | Итог |
|---|---|---|
| R1 | MCP, ядро, операции и UI | Проверенное подключение и работающая основа приложения |
| R2 | EDGPT и SQLite | Независимый сбор, полезное состояние игры и история |
| R3 | Windows | Диагностика и управляемое обслуживание компьютера |
| R4 | Desktop и выпуск | Адресное управление интерфейсом и устанавливаемая v1 |

## EDGPT после #115

X2 слит в [#189](https://github.com/Troyevv/Marvin/pull/189) с фотографиями 28 видов. В [#198](https://github.com/Troyevv/Marvin/issues/198) для PR Testing добавлены снимки ещё 55 видов. Всего 83 из 117, для 34 остаются пробелы. 14.12.2026 Bahuckel одобрил подпись и благодарность в MARVIN и COVAS. [Условия использования фотографий](docs/design/edgpt-flight/implementation/SOURCE-PERMISSIONS.md#edexo-198). [X3](docs/design/edgpt-flight/implementation/X3.md) в [#199](https://github.com/Troyevv/Marvin/pull/199) ожидает совместной игровой проверки с X2.

Владелец утвердил Command, поиск, атлас, научный терминал, пробы и журнал экспедиции. Каталог HUD принят с требованием сбалансировать главное показание с названием объекта, контекстом, прогрессом и результатом. Глобальная переработка оформления не требуется. [Утверждённый дизайн и ТЗ](docs/design/edgpt-flight/implementation/README.md)

| Порядок | Продуктовый пакет | Существующая задача |
|---|---|---|
| 1 | **HUD-A.** Локальные уведомления, содержательность карточек, рабочий контекстный арбитраж с сохранённым приоритетом критических предупреждений. Spansh и EDExo не требуются. [Первая постановка для Astra High](docs/design/edgpt-flight/implementation/ASTRA-HIGH.md#hud-a) | Локальная часть [#90](https://github.com/Troyevv/Marvin/issues/90), основа #62/#115, регрессия #105 |
| 2 | **E1–E4.** Станции, торговцы и временная цель в Command, HUD и MCP → [оснащение](docs/integration/EDGPT-E2.md) → [атлас и верфь](docs/integration/EDGPT-E3.md) → [история, избранное и последняя цель](docs/integration/EDGPT-E4.md) в Command. E3 принят, E4 на проверке. Остальные сценарии #122 открыты | [#122](https://github.com/Troyevv/Marvin/issues/122) и [#91](https://github.com/Troyevv/Marvin/issues/91) |
| 3 | **X1–X3.** Полевой обзор → проверяемый каталог и прогноз → пробы, продажи и экспедиции | [#123](https://github.com/Troyevv/Marvin/issues/123) |

Порядок задаёт очерёдность новых продуктовых пакетов EDGPT. Действующие условия Stabilization, регрессия входной сводки #105 и отдельное разрешение на начало реализации сохраняются. Выпуск локального HUD-A независим от готовности внешних провайдеров. [Постановки, зависимости и приёмка](docs/design/edgpt-flight/implementation/ASTRA-HIGH.md)

## Приоритетное направление Marvin Server MVP

Владелец утвердил Marvin Server как самостоятельное приоритетное направление разработки параллельно [EDGPT #115](https://github.com/Troyevv/Marvin/issues/115). Windows и Linux остаются в одном репозитории. Обе работы идут в отдельных ветках и профилях. При изменениях общих компонентов сохраняются действующие проверки и приёмка Stabilization.

Первый результат — автономный Marvin на Beelink с Debian 13 и собственным Secure MCP Tunnel. Владелец проходит один интерактивный шаг выдачи прав, регистрирует новый read-workflow через штатную форму n8n, подтверждает его на отдельном приватном HTTPS и получает проверенный результат в ChatGPT при выключенном Windows-ПК. Простая первичная настройка для одного владельца и повседневная работа с каталогом без терминала и ручных манифестов — обязательные критерии.

Приоритет — интерактивная настройка прав (#128) и первый рабочий read-вызов через MCP (#129, этап 1). Совместимое обновление на прежнем ID и пути идёт отдельным вторым этапом той же #129 и не задерживает первую поставку. #130 можно вести параллельно. P3b ограничен защищёнными чтениями и n8n change. Административные действия Linux идут через #184. Автоматизированное сопряжение Desktop (#132) начинается после фиксации контракта каталога P2 и имеет самостоятельную Windows-приёмку.

[Техническое задание](docs/integration/Marvin-Server/SPEC.md) · [Родительская Issue #126 и этапы](https://github.com/Troyevv/Marvin/issues/126)

## Задачи и зависимости

Зависимости ниже — условия завершения интеграции задачи. Они не запрещают разработку независимых контрактов/fixtures заранее. R1.1 проверяет image/write/overlay в самом начале; R4.1–R4.2 доводят наблюдение и управление до полноценного продукта.

| Задача | Результат | Зависимости | Статус |
|---|---|---|---|
| [R1.1 · #2](https://github.com/Troyevv/Marvin/issues/2) | Аудит EDGPT и сквозной MCP probe | — | Запись и доставка текста подтверждены в ChatGPT. PNG прочитан в Codex. Оба варианта PNG проверены в обычном ChatGPT, пиксели модели недоступны. A02 открыт в #53. [Отчёт](docs/integration/R1.1-results.md) |
| [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) | Runtime, модули, задачи, IPC, SQLite и start_dev.bat | [R1.1](https://github.com/Troyevv/Marvin/issues/2) | На ПК подтверждены BAT, Amnezia HTTP, задача и сохранение после перезапуска. [Запуск и приёмка на ПК](docs/integration/R1.2.md) |
| [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) | Gateway, разрешения, операции и helper | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Gateway, автоматическая подготовка исполнителя и локальное подтверждение всего плана реализованы. На ПК владельца проверены согласие, отказ, несколько шагов, повышение и откат. Открыты отказ системного UAC на ПК владельца и получение пикселей в ChatGPT (#53). [Протокол](docs/integration/R1.3.md) |
| [R1.4 · #5](https://github.com/Troyevv/Marvin/issues/5) | Overlay, трей, обзор, каталог модулей и оформление согласия, прогресса и истории по утверждённому макету | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Владелец принял реализованные функции и визуальные решения 03.12.2026. [Проверки](docs/integration/R1.4.md) |
| [R1.5 · #25](https://github.com/Troyevv/Marvin/issues/25) | Делегирование Codex и адаптер одиночного кадра | R1.2, R1.3, R1.4 | Принято на Windows. Сквозные текст и Vision подтверждены в общей сборке. [Протокол](docs/integration/R1.5.md) |
| [R1.6 · #29](https://github.com/Troyevv/Marvin/issues/29) | Dot, обычные запросы и автоматический Daily Briefing | R1.5, R1.8 для общей поставки | Рабочий обмен принят. Открыты серия замеров квоты и профильные Vision-сценарии, доставка после перезагрузки в #55 |
| [R1.7 · #33](https://github.com/Troyevv/Marvin/issues/33) | Одиночный Windows Capture | R1.4 | Захват и Codex проверены. Открыты живые сценарии Dot со свежей меткой и проверка разрешённого игрового окна |
| [R1.8 · #45](https://github.com/Troyevv/Marvin/issues/45) | Модульное ядро и общая совместимость | R1.2–R1.4, интеграция #39–42 | Принято владельцем и в main. Остаточная приёмка #53–55 |
| [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) | Сбор, исторический импорт и raw-хранилище | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Сбор и публичная телеметрия работают. Профильная сверка реальных журналов и копии включена в приёмку R2.3 (#8). [Приёмка владельцем](docs/integration/R2.1.md) |
| [R2.2 · #7](https://github.com/Troyevv/Marvin/issues/7) | Игровое состояние, проекции и история | [R2.1](https://github.com/Troyevv/Marvin/issues/6) | Реализация принята владельцем 03.12.2026 в [PR #60](https://github.com/Troyevv/Marvin/pull/60). Сверка реального архива через ChatGPT перенесена в R2.3. [Протокол R2.2](docs/integration/R2.2.md) |
| [R2.3 · #8](https://github.com/Troyevv/Marvin/issues/8) | MCP-запросы, сравнения, аналитика и личный справочник командира | [R2.2](https://github.com/Troyevv/Marvin/issues/7), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Реализованы запросы, отчёты, сравнения и справочник. Открыта ручная приёмка по [протоколу R2.3](docs/integration/R2.3.md), включая [сверку проекций с реальными журналами](docs/ACCEPTANCE.md#r23-archive) |
| [R3.1 · #9](https://github.com/Troyevv/Marvin/issues/9) | Системная диагностика и провайдеры | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | [Реализовано в PR #59](https://github.com/Troyevv/Marvin/pull/59), ожидает приёмки владельцем |
| [R3.2 · #10](https://github.com/Troyevv/Marvin/issues/10) | Диски, файлы и управляемая очистка | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Реализовано в ветке, ожидает приёмки A24/A25 |
| [R3.3 · #11](https://github.com/Troyevv/Marvin/issues/11) | Автозагрузка, службы, задачи и настройки | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R3.4 · #12](https://github.com/Troyevv/Marvin/issues/12) | Процессы и приложения | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | [Реализовано в ветке, ожидает приёмки SYS-04](docs/integration/R3.4.md) |
| [R4.1 · #13](https://github.com/Troyevv/Marvin/issues/13) | Окна, снимки, UIA и координаты | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R4.2 · #14](https://github.com/Troyevv/Marvin/issues/14) | Ввод, управление и экстренная остановка | [R4.1](https://github.com/Troyevv/Marvin/issues/13), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R4.4 · #28](https://github.com/Troyevv/Marvin/issues/28) | Vision Provider и управляемая визуальная сессия | R4.1, R4.2, R1.5 | Запланировано, до R4.3 |
| [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) | Стабилизация, приёмка и Windows-релиз (Marvin.exe) | Обязательные задачи v1, включая #25, #28, #33 и #45 | Запланировано |
| [R4.3.1 · Обновления Windows](docs/integration/Windows-Updates.md) | Однократная установка, Stable/Preview через GitHub Releases, безопасная остановка, миграции и возврат всей установки | Подзадача поставки R4.3 (#15), контракты R1.2/R1.8 и владельцев хранилищ | Архитектура согласована в #70. Установщик, обновление и восстановление проходят приёмку U01–U10 в [PR #71](https://github.com/Troyevv/Marvin/pull/71) |
| [R4.3.2 · Первоначальная настройка](docs/integration/Onboarding.md) | От первого запуска до своего плагина и первого запроса из ChatGPT, локальный режим, выбор модулей и прав, необязательный Codex и правила Dot | R1.2–R1.5, R1.8, установщик и профиль R4.3.1. Событийное делегирование зависит от #57 | Архитектура согласована. Приёмка на чистых Windows 10/11 x64 запланирована |
| [R4.3.3 · Официальные модули #75](https://github.com/Troyevv/Marvin/issues/75) | Минимальный Core, единый менеджер и каталог EDGPT, System, Dot, Codex и Desktop, автоматическая миграция монолита | Начало реализации после интеграции Auto Updater [#71](https://github.com/Troyevv/Marvin/pull/71), Onboarding [#73](https://github.com/Troyevv/Marvin/pull/73) и оптимизации CI [#77](https://github.com/Troyevv/Marvin/issues/77) | [Архитектура](docs/integration/Module-Manager.md) и [результаты прототипа EDGPT](docs/integration/EDGPT-Module-Pilot.md) приняты. Предстоят проверка первого потребителя, перенос ещё четырёх модулей и приёмка M01–M15 |
| [Приёмка PR · #84](docs/integration/PR-Testing.md) | Временный запуск Portable из GitHub Actions с копией рабочего профиля | Установленный Marvin и Windows ZIP | Реализация на приёмке отдельно от R3.4 |

К исходным задачам выпуска в трекере добавлены [R1.5 · Codex](https://github.com/Troyevv/Marvin/issues/25), [R1.7 · захват Windows](https://github.com/Troyevv/Marvin/issues/33) и [R4.4 · визуальное управление](https://github.com/Troyevv/Marvin/issues/28). При внешних ограничениях платформы выпуск v1 может состояться до завершения [R1.6 · Dot и Daily Briefing](https://github.com/Troyevv/Marvin/issues/29). Актуальный порядок и зависимости согласованы в [трекере проекта](https://github.com/Troyevv/Marvin/issues/1).

Каждая issue содержит цель, объём, критерии приёмки и ссылки на профильные требования. Допустимо несколько связных PR для одной крупной задачи; issue закрывается после всей приёмки, а не после первого каркаса.


В рамках R1.4 владелец подтвердил доставку семи ревизий ответа через MCP и завершил ручную приёмку. [Протокол и записи Windows](design-qa.md) · [PR #27](https://github.com/Troyevv/Marvin/pull/27).

В R1.2 реализованы сохранение маршрута Secure MCP Tunnel (напрямую, HTTP или SOCKS5), запуск через общий bootstrap, профильный запуск EDGPT с клиентами 0.0.13 и 0.0.21, проверенная резервная загрузка и диагностика подключения. На ПК остаются direct, SOCKS5 и обрыв действующего прокси по A04. В R4.3 сценарии повторяются через EXE по A35. [Сценарии приёмки](docs/ACCEPTANCE.md#проверка-прокси-secure-mcp-tunnel--a04--a35)

## Порядок работы

1. R2.2 принят владельцем. R2.3 (#8) использует проекции из слитого [PR #60](https://github.com/Troyevv/Marvin/pull/60) для публичных MCP-запросов и сверки с реальным архивом.
2. Параллельно вести R3.1 (#9) и R4.1 (#13) в отдельных ветках. R3.1 задаёт источники диагностики для R3.2–R3.4. После стабилизации этих контрактов три подэтапа могут идти параллельно с общим механизмом планов, согласия и аудита. R4.1 развивает уже принятый сервис одиночного захвата, добавляя UIA и наблюдение.
3. После R4.1 реализовать R4.2 (#14) с вводом, проверкой цели и экстренной остановкой. R4.4 (#28) использует их через общий контракт визуальных сессий. R4.3 (#15) завершает обязательные направления, сквозную приёмку и поставку Marvin.exe.
4. R1.6.1 (#49) можно готовить параллельно на локальных событиях после согласования стабильных контрактов R2/R3 и планов операций. Интеграцию Action Center с Windows и делегирование Dot → Codex привязывать к готовности провайдеров и событийного контура. Выпуск v1 сохраняет приоритет.

QA-02 [#53](https://github.com/Troyevv/Marvin/issues/53) проверяет прямое чтение PNG обычным ChatGPT, QA-03 [#54](https://github.com/Troyevv/Marvin/issues/54) — автоматическое обновление клиентского каталога, QA-14 [#55](https://github.com/Troyevv/Marvin/issues/55) — доставку обоих событий Dot после полной перезагрузки Windows.

## Отложено с низким приоритетом

- [#120](https://github.com/Troyevv/Marvin/issues/120) · Ускорение полного анализа системного тома. Цель 5–7 секунд не достигнута. Владелец временно принимает 151 секунду на сборке #644. Критерий 1,25× относительно WinDirStat 2.2.2 не подтверждён. Оптимизация остановлена по решению владельца, приоритет у стабильности PR Testing и подключения ChatGPT.

## Опциональные расширения

[Steam #238](docs/integration/Steam.md) — Backend и MCP приняты в #239. [PR 2 с интерфейсом](docs/integration/Steam-UI.md) проходит отдельную приёмку. Market и исполнение на Marvin Server в эту поставку не входят.

Требования R5–R11 остаются в [главном трекере](https://github.com/Troyevv/Marvin/issues/1) и исходных задачах.

| Этап | Объём и зависимости |
|---|---|
| [R2.4 · #62](https://github.com/Troyevv/Marvin/issues/62) | Локальный игровой HUD и трекер EDGPT после R2.1, R2.2, R1.4 и Modular Core. Реализовано в отдельной ветке, ожидает физического игрового сеанса. [Протокол и матрица источников](docs/integration/R2.4.md) |
| [R1.6.1 · #49](https://github.com/Troyevv/Marvin/issues/49) | Proactive Assistant, единый Event Engine, Action Center и делегирование Dot → Codex с отдельным согласием, корреляцией, лимитами и защитой от циклов. После базовых Dot и R1.8. [Общий контракт #58](https://github.com/Troyevv/Marvin/pull/58), [реализация на проверке #57](https://github.com/Troyevv/Marvin/pull/57). Устойчивая очередь Autonomous Discovery принадлежит Dot; репозиторный PR/CI — приёмка R12.6 (#50). Сквозная приёмка у владельца открыта. |
| [R5 · #26](https://github.com/Troyevv/Marvin/issues/26) | После v1.0 и приёмки #75. Публичный Plugin SDK, инфраструктура независимых разработчиков, доверие и проверяемая изоляция сторонних пакетов расширяют единые формат, реестр и lifecycle R4.3.3. |
| [R12 · #50](https://github.com/Troyevv/Marvin/issues/50) | GitHub Integration & Development Center. Мониторинг репозиториев, PR, issues и CI, фирменная иконка GitHub и обновление окна «О Marvin» по фактическим метаданным. После #15 и #45, с интеграциями Dot, Codex и Action Center по готовности. |
| [R13 · #51](https://github.com/Troyevv/Marvin/issues/51) | Steam Integration & Steam Market Notifications. Библиотека, сессии и уведомления площадки из подтверждённых источников. После #15 и #45, без автоматической торговли. |
| [R14 · #52](https://github.com/Troyevv/Marvin/issues/52) | Finance & Banking с приоритетом Т-Банка и Совкомбанка. Выписки, официальные адаптеры при доступности, зашифрованное локальное хранение и аналитика. После #15 и #45. Банковский доступ только на чтение. |

## Трассировка требований

| Требование из ТЗ | Основные задачи |
|---|---|
| MCP-01 | [R1.1 · #2](https://github.com/Troyevv/Marvin/issues/2), [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) |
| CORE-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) |
| JOB-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) |
| STORE-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3), [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6), [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) |
| OPS-01 | [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) |
| UI-01 | [R1.4 · #5](https://github.com/Troyevv/Marvin/issues/5) |
| ED-01 | [R1.5 · #25](https://github.com/Troyevv/Marvin/issues/25) | Делегирование Codex и адаптер одиночного кадра | R1.2, R1.3, R1.4 | Принято на Windows. Сквозные текст и Vision подтверждены в общей сборке. [Протокол](docs/integration/R1.5.md) |
| [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) |
| ED-02 | [R2.2 · #7](https://github.com/Troyevv/Marvin/issues/7) |
| ED-03 | [R2.3 · #8](https://github.com/Troyevv/Marvin/issues/8) |
| SYS-01 | [R3.1 · #9](https://github.com/Troyevv/Marvin/issues/9) |
| SYS-02 | [R3.2 · #10](https://github.com/Troyevv/Marvin/issues/10) |
| SYS-03 | [R3.3 · #11](https://github.com/Troyevv/Marvin/issues/11) |
| SYS-04 | [R3.4 · #12](https://github.com/Troyevv/Marvin/issues/12) |
| DESK-01 | [R4.1 · #13](https://github.com/Troyevv/Marvin/issues/13) |
| DESK-02 | [R4.2 · #14](https://github.com/Troyevv/Marvin/issues/14) |
| REL-01 | [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) |

Матрица A01–A37 (включая оба способа запуска в A04/A35) в [ACCEPTANCE.md](docs/ACCEPTANCE.md) связывает результат с проверкой. До фактического испытания пункты не считаются выполненными. Ограничение исходных данных игры отличается от отсутствия реализации обработчика.

## Входные условия

Для R1.1 установлен [источник EDGPT](docs/integration/EDGPT.md). Владелец подключил Marvin к своему workspace через отдельный Secure MCP Tunnel. [Проверка на ПК](docs/integration/R1.1.md).

Для платформенной приёмки потребуется Windows-стенд и доступ к целевому MCP-подключению. Отсутствие такой среды не мешает работе с fixtures, но не позволяет объявить нативный сценарий проверенным.

## Текущая контрольная точка

Общая сборка R1.8 принята, все шесть веток интегрированы. Статусы оставшихся критериев и сведения о повторных запусках CI приведены в [протоколе R1.8](docs/integration/R1.8.md).

- E6б · Серверное расписание, ручное обновление брифинга с Android и Windows, личные находки реализованы в коде. Живой переход платформенных подписок и проверка на семейных устройствах выполняются отдельно с владельцем.
