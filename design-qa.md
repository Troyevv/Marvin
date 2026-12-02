# R1.4 · Визуальная приёмка центра управления Marvin

**Статус — требуется повторная пользовательская приёмка.** Предыдущая реализация отклонена. Актуальные попарные снимки, измерения и процедуры размещены в [отчёте повторной сверки](docs/design/r1.4/owner-recheck.md). Ниже сохранены материалы предыдущего прогона для сравнения версий.

50 экранов, состояний и положений прокрутки сняты на Windows в трёх размерах. В галерее 150 изображений. Каждая ссылка ведёт на полный кадр окна. Заключение относится к ревизии `56f0b3e` и прогону Windows с tunnel-client 0.0.21.

[Обзор](docs/design/r1.4/screens/wide/overview.webp) · [Согласие на изменение](docs/design/r1.4/screens/wide/plan.webp) · [Частичный результат](docs/design/r1.4/screens/wide/visual-partial.webp) · [Ответ с таблицей](docs/design/r1.4/screens/medium/answer.webp)

## Сопоставление с эталоном

Слева показан утверждённый HTML в Chromium, справа — тот же маршрут в нативном приложении. Основные окна сопоставлены при ширине 1100 пикселей. В эталоне уже заполнены история графика и игровые данные. На стенде Marvin показывает полученные от Windows значения, фактическое состояние подключения и доступность источников.

[![Обзор, модули, история и подключение](docs/design/r1.4/compare-shell.webp)](docs/design/r1.4/compare-shell.webp)

[![Подтверждение и отдельное окно ответа](docs/design/r1.4/compare-decision.webp)](docs/design/r1.4/compare-decision.webp)

Исходники эталона сохранены без изменений. [Интерактивный HTML](docs/design/r1.4/Marvin_Control_Center.html) · [Архив React](docs/design/r1.4/Marvin_Control_Center_Source.zip)

## Что изменилось после просмотра снимков

| Участок | Наблюдение и исправление |
| --- | --- |
| Обзор и каталог | Значение датчика крупнее названия и подписи. Процент использования и температура разделены. Диски показывают занятое и свободное место полосой. В узком окне карточки перестраиваются в две колонки, зависимости между показателями остаются видны по подписям и единицам. |
| Навигация и история | При уменьшении ширины статус соединения и «Стоп» переходят на отдельную строку. Фильтры и поиск переносятся, лента показывает тип, действие и время. Идентификатор открывается в подробностях. |
| План | Риск, область действия, запрос UAC и условия отката вынесены перед списком. Для каждого значения реестра показаны имя, раздел и пара «До / После». Отпечаток плана и идентификаторы раскрываются отдельно. Решение становится доступным после отрисовки конкретного плана. |
| Результаты | Статус, число проверенных шагов и прогресс видны в шапке. При частичном выполнении у каждого шага свой итог. У неприменённого шага целевое значение подписано «По плану». Откат открывает отдельное согласие. |
| Overlay | Заголовки, акценты, строки таблицы, список, цитата и код имеют собственное оформление. Широкие таблицы и код прокручиваются внутри блока. Кнопка копирования сохраняет исходный Markdown. |
| Узкое окно | Основной текст сохраняет размер. Длинные экраны прокручиваются. В диалоге решения прокручивается тело, обе кнопки доступны внизу. Для обзора, подключения, настроек overlay и технических деталей приложены дополнительные положения прокрутки. |

Основной текст интерфейса имеет размер 15 логических пикселей, текст ответов по умолчанию — 16. Контраст основного текста с фоном карточки составляет 14,56∶1, вторичного — 8,34∶1, текста кнопки подтверждения с её заливкой — 7,73∶1. Коэффициенты рассчитаны по относительной яркости цветов темы.

## Среда и проверки

- Windows x64 в GitHub Actions, Qt 6.11.3, платформа `windows`, программный Qt Quick. Снимки сделаны через `QQuickWindow.grabWindow()`. Для каждой ширины движок заново рассчитывал разметку. В репозитории опубликованы WebP без потерь с проверкой пикселей относительно исходных PNG. [Скачать исходные PNG](https://github.com/Troyevv/Marvin/actions/runs/46907119835/artifacts/15617363571)
- Центр снимался при 1440 × 960, 1100 × 800 и 768 × 650. Размер диалогов ограничивает рабочая область Windows. Для overlay использованы ширины 600, 490 и 360 пикселей. В каждой строке галереи указаны фактические размеры.
- Стенд использовал временный профиль, обычный runtime, SQLite и локальный MCP. Для управляемых снимков ошибки, частичного выполнения и отката использовался тестовый исполнитель в памяти. Независимая регрессия R1.3 выполняла операции с настоящими тестовыми DWORD в HKCU и HKLM и проверяла нативный helper.
- На Windows зарегистрированы закрытие в трей, открытие того же центра через обработчик двойного щелчка и сохранение активного HWND при появлении ответа. Через MCP проверены очередь «Не беспокоить», показ, повтор ID, закрепление, копирование, история, отказ от снимка и передача PNG тестового окна после отдельного согласия.
- Обе версии официального tunnel-client, 0.0.13 и 0.0.21, проверены на Windows и Linux. В Windows выполнен 51 тест для каждого клиента. В Linux выполнены 44, ещё семь требуют Windows. Сборка wheel и sdist прошла. [Матрица регрессии](https://github.com/Troyevv/Marvin/actions/runs/46907119835)
- Отдельно на Linux запускался Qt с `QT_SCALE_FACTOR=1.25` и `1.5`. Изменение масштаба самого приложения до 125% и 150% отражено в галерее Windows.

На Linux с программным рендерингом замерили процессорное время за два интервала по 30,5 с. При открытом обзоре UI использовал 1,84% одного логического ядра, runtime — 1,18%. При скрытом окне значения составили 0,62% и 0,66%, за этот интервал UI не опрашивал датчики. Результат относится к этому стенду.

Физическое отключение второго монитора с другим DPI, фокус поверх полноэкранной Elite Dangerous, ручной отказ в системном окне UAC и получение пикселей в пользовательском чате ChatGPT остаются для проверки на целевом ПК. Автоматическая проверка отказа UAC использовала имитацию ответа Windows. [Протокол R1.3](docs/integration/R1.3.md)

## Полноразмерные снимки

### Центр управления

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Обзор системы | [1440 × 960](docs/design/r1.4/screens/wide/overview.webp) | [1100 × 800](docs/design/r1.4/screens/medium/overview.webp) | [768 × 650](docs/design/r1.4/screens/compact/overview.webp) |
| Модули и последние действия на обзоре | [1440 × 960](docs/design/r1.4/screens/wide/overview-more.webp) | [1100 × 800](docs/design/r1.4/screens/medium/overview-more.webp) | [768 × 650](docs/design/r1.4/screens/compact/overview-more.webp) |
| Каталог модулей | [1440 × 960](docs/design/r1.4/screens/wide/modules.webp) | [1100 × 800](docs/design/r1.4/screens/medium/modules.webp) | [768 × 650](docs/design/r1.4/screens/compact/modules.webp) |
| Задачи при первом запуске | [1440 × 960](docs/design/r1.4/screens/wide/tasks.webp) | [1100 × 800](docs/design/r1.4/screens/medium/tasks.webp) | [768 × 650](docs/design/r1.4/screens/compact/tasks.webp) |
| Очередь после выполнения | [1440 × 960](docs/design/r1.4/screens/wide/tasks-completed.webp) | [1100 × 800](docs/design/r1.4/screens/medium/tasks-completed.webp) | [768 × 650](docs/design/r1.4/screens/compact/tasks-completed.webp) |
| Результат проверки хранилищ | [680 × 749](docs/design/r1.4/screens/wide/job-detail.webp) | [580 × 640](docs/design/r1.4/screens/medium/job-detail.webp) | [445 × 520](docs/design/r1.4/screens/compact/job-detail.webp) |
| История при первом запуске | [1440 × 960](docs/design/r1.4/screens/wide/history.webp) | [1100 × 800](docs/design/r1.4/screens/medium/history.webp) | [768 × 650](docs/design/r1.4/screens/compact/history.webp) |
| История после операций | [1440 × 960](docs/design/r1.4/screens/wide/history-completed.webp) | [1100 × 800](docs/design/r1.4/screens/medium/history-completed.webp) | [768 × 650](docs/design/r1.4/screens/compact/history-completed.webp) |
| Подробности события | [1440 × 960](docs/design/r1.4/screens/wide/audit-detail.webp) | [1100 × 800](docs/design/r1.4/screens/medium/audit-detail.webp) | [768 × 650](docs/design/r1.4/screens/compact/audit-detail.webp) |
| Выключенный модуль | [1440 × 960](docs/design/r1.4/screens/wide/module-off.webp) | [1100 × 800](docs/design/r1.4/screens/medium/module-off.webp) | [768 × 650](docs/design/r1.4/screens/compact/module-off.webp) |
| Обзор при масштабе интерфейса 125% | [1440 × 960](docs/design/r1.4/screens/wide/scale-125.webp) | [1100 × 800](docs/design/r1.4/screens/medium/scale-125.webp) | [768 × 650](docs/design/r1.4/screens/compact/scale-125.webp) |
| Обзор при масштабе интерфейса 150% | [1440 × 960](docs/design/r1.4/screens/wide/scale-150.webp) | [1100 × 800](docs/design/r1.4/screens/medium/scale-150.webp) | [768 × 650](docs/design/r1.4/screens/compact/scale-150.webp) |

### Модуль «Система»

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Оборудование | [1440 × 960](docs/design/r1.4/screens/wide/system-0.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-0.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-0.webp) |
| Диски | [1440 × 960](docs/design/r1.4/screens/wide/system-1.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-1.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-1.webp) |
| Процессы | [1440 × 960](docs/design/r1.4/screens/wide/system-2.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-2.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-2.webp) |
| Автозагрузка | [1440 × 960](docs/design/r1.4/screens/wide/system-3.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-3.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-3.webp) |
| Службы и планировщик | [1440 × 960](docs/design/r1.4/screens/wide/system-4.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-4.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-4.webp) |
| Приложения | [1440 × 960](docs/design/r1.4/screens/wide/system-5.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-5.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-5.webp) |
| Сеть | [1440 × 960](docs/design/r1.4/screens/wide/system-6.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-6.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-6.webp) |
| События | [1440 × 960](docs/design/r1.4/screens/wide/system-7.webp) | [1100 × 800](docs/design/r1.4/screens/medium/system-7.webp) | [768 × 650](docs/design/r1.4/screens/compact/system-7.webp) |

### Модуль EDGPT

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Сводка | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-0.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-0.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-0.webp) |
| Корабль | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-1.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-1.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-1.webp) |
| Материалы | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-2.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-2.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-2.webp) |
| Миссии | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-3.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-3.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-3.webp) |
| Сессии | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-4.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-4.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-4.webp) |
| Источники | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-5.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-5.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-5.webp) |
| Справочник | [1440 × 960](docs/design/r1.4/screens/wide/edgpt-6.webp) | [1100 × 800](docs/design/r1.4/screens/medium/edgpt-6.webp) | [768 × 650](docs/design/r1.4/screens/compact/edgpt-6.webp) |

### Модуль Desktop

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Доступ к рабочему столу | [1440 × 960](docs/design/r1.4/screens/wide/desktop.webp) | [1100 × 800](docs/design/r1.4/screens/medium/desktop.webp) | [768 × 650](docs/design/r1.4/screens/compact/desktop.webp) |

### Настройки

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Подключение | [1440 × 960](docs/design/r1.4/screens/wide/settings-0.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-0.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-0.webp) |
| Доступ | [1440 × 960](docs/design/r1.4/screens/wide/settings-1.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-1.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-1.webp) |
| Окно ответов | [1440 × 960](docs/design/r1.4/screens/wide/settings-2.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-2.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-2.webp) |
| Данные | [1440 × 960](docs/design/r1.4/screens/wide/settings-3.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-3.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-3.webp) |
| Приложение | [1440 × 960](docs/design/r1.4/screens/wide/settings-4.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-4.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-4.webp) |
| Подключение · нижняя часть | [1440 × 960](docs/design/r1.4/screens/wide/settings-0-more.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-0-more.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-0-more.webp) |
| Окно ответов · нижняя часть | [1440 × 960](docs/design/r1.4/screens/wide/settings-2-more.webp) | [1100 × 800](docs/design/r1.4/screens/medium/settings-2-more.webp) | [768 × 650](docs/design/r1.4/screens/compact/settings-2-more.webp) |
| Ошибка параметров подключения | [1440 × 960](docs/design/r1.4/screens/wide/connection-error.webp) | [1100 × 800](docs/design/r1.4/screens/medium/connection-error.webp) | [768 × 650](docs/design/r1.4/screens/compact/connection-error.webp) |

### Операции и согласие

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| План для текущего пользователя | [680 × 749](docs/design/r1.4/screens/wide/plan.webp) | [580 × 640](docs/design/r1.4/screens/medium/plan.webp) | [445 × 520](docs/design/r1.4/screens/compact/plan.webp) |
| План для всего компьютера и UAC | [680 × 749](docs/design/r1.4/screens/wide/plan-machine.webp) | [580 × 640](docs/design/r1.4/screens/medium/plan-machine.webp) | [445 × 520](docs/design/r1.4/screens/compact/plan-machine.webp) |
| Раскрытые технические подробности плана | [680 × 749](docs/design/r1.4/screens/wide/plan-details.webp) | [580 × 640](docs/design/r1.4/screens/medium/plan-details.webp) | [445 × 520](docs/design/r1.4/screens/compact/plan-details.webp) |
| Ход выполнения | [680 × 749](docs/design/r1.4/screens/wide/progress.webp) | [580 × 640](docs/design/r1.4/screens/medium/progress.webp) | [445 × 520](docs/design/r1.4/screens/compact/progress.webp) |
| Успешное выполнение | [680 × 749](docs/design/r1.4/screens/wide/result.webp) | [580 × 640](docs/design/r1.4/screens/medium/result.webp) | [445 × 520](docs/design/r1.4/screens/compact/result.webp) |
| Частичное выполнение | [680 × 749](docs/design/r1.4/screens/wide/visual-partial.webp) | [580 × 640](docs/design/r1.4/screens/medium/visual-partial.webp) | [445 × 520](docs/design/r1.4/screens/compact/visual-partial.webp) |
| Ошибка выполнения | [680 × 749](docs/design/r1.4/screens/wide/visual-failure.webp) | [580 × 640](docs/design/r1.4/screens/medium/visual-failure.webp) | [445 × 520](docs/design/r1.4/screens/compact/visual-failure.webp) |
| План отката | [680 × 749](docs/design/r1.4/screens/wide/rollback.webp) | [580 × 640](docs/design/r1.4/screens/medium/rollback.webp) | [445 × 520](docs/design/r1.4/screens/compact/rollback.webp) |
| Отказ от плана | [680 × 749](docs/design/r1.4/screens/wide/declined.webp) | [580 × 640](docs/design/r1.4/screens/medium/declined.webp) | [445 × 520](docs/design/r1.4/screens/compact/declined.webp) |
| Завершённый откат | [680 × 749](docs/design/r1.4/screens/wide/restored.webp) | [580 × 640](docs/design/r1.4/screens/medium/restored.webp) | [445 × 520](docs/design/r1.4/screens/compact/restored.webp) |
| Одноразовое согласие на передачу изображения | [680 × 749](docs/design/r1.4/screens/wide/capture-consent.webp) | [580 × 640](docs/design/r1.4/screens/medium/capture-consent.webp) | [445 × 520](docs/design/r1.4/screens/compact/capture-consent.webp) |

### Сообщения

| Экран или состояние | Широкое окно | Среднее окно | Компактное окно |
| --- | --- | --- | --- |
| Ответ ChatGPT в отдельном окне | [600 × 432](docs/design/r1.4/screens/wide/answer.webp) | [490 × 432](docs/design/r1.4/screens/medium/answer.webp) | [360 × 432](docs/design/r1.4/screens/compact/answer.webp) |
| Цитата и код в ответе | [600 × 432](docs/design/r1.4/screens/wide/answer-code.webp) | [490 × 432](docs/design/r1.4/screens/medium/answer-code.webp) | [360 × 432](docs/design/r1.4/screens/compact/answer-code.webp) |
| Сообщение, открытое из истории | [680 × 749](docs/design/r1.4/screens/wide/message-history.webp) | [580 × 640](docs/design/r1.4/screens/medium/message-history.webp) | [445 × 520](docs/design/r1.4/screens/compact/message-history.webp) |
