# Инвентаризация тестов и визуальных доказательств Marvin

Приложение к [аудиту CI/CD](ci-pr-gate-2026-12-19.md). Ревизия `f5b215ae`. В выборке 105 корневых `tests/test_*.py` (1 119 объявленных test methods), 32 Server-модуля (337), семь тестов harness в `ci/` (49) и три нативных CTest в `native/system-directory-scan/tests`. В `tests/` также 84 Python-сценария/вспомогательных файла вне discovery, четыре PowerShell-сценария и шесть файлов сценариев или fixtures с другими расширениями. Объявленные методы посчитаны статически, число исполнений зависит от параметризации и пропусков. Анализ охватывает все эти входы и девять workflow в дереве `main`. Родственные тесты сгруппированы по границе риска, отдельные случаи удаления названы ниже. [Источники тестов](https://github.com/Troyevv/Marvin/tree/f5b215ae9606d915b5666549cf196711e0951d69/tests) · [Маршрутизация suite](../../ci/suite.py)

## Решения по рискам

| Категория | Что оставить или изменить |
|---|---|
| Необходимые | Публичный MCP и ожидаемый ответ, разрешения и отзыв до эффекта, живые native boundary, изоляция профиля, запись и миграция данных, воспроизведение журнала, установка/подпись/восстановление, стабильные основные сценарии Windows, Server, Dot, Codex, EDGPT, Steam и Media. Оставить один дешёвый тест на каждую существенную границу и один настоящий сквозной путь, где mock не наблюдает риск. |
| Нестабильные и полезные | Ожидание состояния Loader/кадра, квитанции установки и приёмки, drain фоновых записей, управление временем, реальные проверки фокуса и оболочки, HUD под активным потоком. Сохранять утверждение о результате, заменить случайные задержки управляемыми сигналами и барьерами. |
| Дублирующиеся | Один сценарий прохождения действия, одна настройка fixtures с различиями по риску, один источник нативного визуального доказательства. Раздельные права пользователя, транспорт и настоящий установленный пакет имеют разные исходы. |
| Устаревшие | Исторические ветви для закрытых #27/#225 и проектные парные сравнения с фиксированными SHA в обязательном пути. Для архивного Updater и совместимости сначала установить фактическую нижнюю границу поддержки. |
| Внутренние детали | Снять зависимость теста от точной формы YAML, размера списка во внутреннем mock, идентичности единичного буфера и точного счётчика SDK вызовов, если пользовательский и ресурсный инвариант проверен. Не удалять тест на изоляцию нативного ABI, повторное использование ограниченной памяти или независимость секретов. |
| Комбинаторика | Одна нативная проверка API/поведения Windows, специфическая проверка Linux/Server и минимальный wire каждого поддерживаемого клиента. Сократить пересечения тем, DPI, record backend и платформ, где один и тот же риск уже подтверждён. |
| Дорогие или редкие | Полные исторические переходы, двухчасовые нагрузочные эксперименты, real Shell/ARM вне затронутой области, архивный BIOS/VM сценарий прерывания процесса, широкие DPI/visual сравнения и профилирование. Запуск по изменению потребителя, по запросу либо при выпуске, которому требуется соответствующая гарантия. У каждого сценария есть штатная точка входа. |

## Конкретные изменения

| Действие | Файлы и случаи | Что покрывает риск после изменения |
|---|---|---|
| Удалить исторические блоки | `runtime.yml` — `Load the owner-tested Media baseline` для #225, ветка 773 в `Measure native Windows Media and exercise ranking refresh`, `Measure pre-iteration baseline on the same Windows desktop` для #27. Удалить связанные fetch/worktree/copy из обязательного пути. | Обычная Media-навигация и refresh в UI. Парное измерение по текущей базе при реальной регрессии. Исторический отчёт и утверждённые эталоны остаются источниками дизайна. [Media](../../.github/workflows/runtime.yml#L375) · [#27](../../.github/workflows/runtime.yml#L710) |
| Удалить обязательный повтор исторических сравнений | `edgpt-cockpit.yml` — клонирование baselines `ca60638b`, `6ad4d574`, производство `before/after` при каждом cockpit; убрать `Compare baseline and native shell UI cost` и E3 `Measure E3 search and atlas` из обязательного профиля. `engineering_visual.py`, `covas_performance.py`, `encyclopedia_perf.py` оставить с адресным запуском, общие fixtures `covas_visual.py` используются другими тестами. | Native HUD/Command, фокус и хоткей, реальная телеметрия, обычная геометрия и крайний масштаб при изменении Flight. Сравнение при изменении производительности использует фактическую базу изменения, малый профиль сценария и сопоставимую среду. [cockpit workflow](../../.github/workflows/edgpt-cockpit.yml#L37) |
| Снять зафиксированную цель из тестов самого измерителя | Удалить `TimingSeriesTests.test_historical_full_runs_exceed_the_budget_even_without_reattempts` из `ci/test_timing.py`. Переработать `test_thresholds_and_unverified_start` в проверку неизвестного push, квантилей и повторов без порогов 600/900 с. Убрать `exceeds_budget` из будущей отчётности `ci/timing_series.py` после проверки потребителей. | Сохранить `ci/pr-102.csv` как историческое доказательство, статистику и корректную дедупликацию. Ни медиана, ни максимум фиксированного CSV не являются поведением продукта. [Тесты метрики](../../ci/test_timing.py#L30) |
| Заменить проверки текстовой формы | `ci/test_candidate.py::WindowsToolchain.test_windows_bootstrap_matches_packaging` и `test_installed_sdk_is_selected_even_on_newer_runners`. После общего источника версий удалить регулярные выражения, требующие буквальные конструкции YAML. | Проверить реально выбранный Python для bootstrap и для wheel и SDK при запуске recipe. Оставить `test_archive_corruption`, `test_mixed_files_and_changed_manifest`, раннюю попытку в том же run, хеш и привязку версии. [WindowsToolchain](../../ci/test_candidate.py#L99) |
| Удалить повторное исполнение Media UI в одном OS/profile | `runtime.yml` запускает `tests/test_media_ui.py` в Windows 0.0.13, а полный discovery в Windows 0.0.21 включает тот же файл. Оставить единственный нативный профиль, убрать вызов из шага замеров либо явно маршрутизировать единственного владельца. Отдельно проверить coverage, которое сейчас дают Linux/offscreen и Windows native режимы. | `test_routing`, `test_first_media_frame`, работа настроек, уведомления и реально скрытые hotkeys. Неизменившиеся ожидания проверяются один раз, Win32 hotkeys получают нативный эффект. [Повтор в runtime](../../.github/workflows/runtime.yml#L387) · [Discovery](../../ci/suite.py#L113) |
| Объединить однотипную Steam-регрессию | В `test_steam_stabilization.py` объединить `test_resource_404_does_not_pause_healthy_game` и `test_404_then_healthy_game_still_updates` в один сценарий с фиксацией обеих постусловий. Связать `test_cancel_closes_actual_transport_before_reusing_slot` и `test_actual_httpx_stream_is_closed_on_cancel_and_stop` общим loopback fixture с таблицей cancel/stop, сохраняя один путь для настоящего закрытия транспорта. | 404 одного ресурса не останавливает здоровый, cancel/stop освобождают реальный слот и HTTP stream, нет побочных записей. `test_stop_joins_inflight_sqlite_transaction_and_rolls_back_stale_result` — отдельный обязательный риск. [Steam stabilization](../../tests/test_steam_stabilization.py) |
| Заменить детализацию производительных тестов | `test_native_directory_scan.py::test_poll_reuses_one_buffer_for_data_and_timeouts` проверять ограниченный рост буферов и выдачу страниц/timeout, а не идентичность конкретного Python-объекта, если она не часть ABI. `test_steam_performance_data.py::test_tls_trust_is_prepared_once_without_sharing_cookies_or_keys` сохранить независимость секретов во всех путях, проверку ровно одного построения перенести в профильный измеритель, если отсутствие лишних аллокаций и задержек подтверждено. | Объём памяти, нативная граница ABI, корректная отмена и раздельные cookies/keys. Не удалять CTest-оракул `snapshot_store.cpp`, churn и prefix, покрывающие native алгоритм. [Scanner](../../tests/test_native_directory_scan.py#L90) · [Steam data](../../tests/test_steam_performance_data.py#L20) |
| Убрать исследовательский прототип P5 из общего discovery | `tests/test_p5_probe.py` проверяет синтетический эксперимент `tests/p5_probe.py`, включая ровно пять инструментов прототипа и искусственную эмуляцию двух устройств. Перенести оба в единый ручной эксперимент, затем убрать сам эксперимент из активной инфраструктуры после закрытия открытого compatibility вопроса. | При появлении продукта P5 проверять соответствующий реальный MCP endpoint, разделение устройств и корреляцию доставки в его Server профиле. Действующие проверки production Dot, Server revoke и device pairing остаются. [Назначение пробы](../integration/Marvin-Server/P5-probes.md) |
| Объединить lifecycle/visual сценарии Dot | `test_dot_ui.py`, `dot_visual_capture.py`, `briefing_windows.py`, `dot_activity_capture.py` и `proactive_windows_capture.py`: оставить один быстродействующий UI сценарий выбора grant, пустого/готового брифинга и недоступного действия. В `test_dot_lifecycle.py`/ `test_dot_channel_registration.py` сделать общую фикстуру для restart/revoke/expired, с таблицей независимости requests, briefings, proactive. | Каждая из трёх цепочек доставки имеет своё доказательство на границе регистрации, отзыва и ответа. Отдельный native end-to-end остаётся для изменения события, показа, фокуса или воспроизведения дефекта. |
| Сократить полноформатные архивные прогоны | `policy_branch_switch.py` сейчас запускает R1.4/1.5/1.6/1.7 на одном профиле. Оставить `test_policy_versions.py` для актуального формата, legacy/future и старого writer, `test_policy_crash.py` для отказа записи. Перенести архивную последовательность целиком в профиль изменения формата или релиза с такой совместимостью. `tests/test_file_analytics_migration.py` и `...WindowsUpdates...test_oldest_and_previous_owner_schemas_migrate_on_copies` оставить как компактные данные владельца, сверить дублирование snapshot и переходов после выбора поддерживаемых схем. | Отказ для неизвестной схемы, отзыв без воскрешения полномочий, сохранность WAL и пользовательской истории, replay после сбоев. Дешёвый тест миграции сохраняется даже при выводе старого бинарника из регулярного прогона. [Ветки политики](../../tests/policy_branch_switch.py) · [Профиль политики](../../.github/workflows/runtime.yml#L165) |
| Свернуть семь версий QA в проверяемые пути | `packaging/windows-update-fixtures.ps1`, `update-cycle.py`, `update-layout.py`, `windows-update-test.ps1`. Для общего release/update маршрута использовать по одной поддерживаемой исходной версии, успешному target и заведомо сбойному target. Отдельный сценарий interruption запускается на своём одноразовом состоянии, а не вынуждает ещё раз пройти unrelated PR Testing switch/retry. .31/.143, обе версии Velopack и расширенный channel roundtrip — по изменению профиля перехода и перед соответствующим релизом. `update-layout.py` — по изменению update UI. | Подтверждение пакета, сохранившаяся история и права, правильный предыдущий Setup, реальный offline rollback, контроль прерываний между фазами и отказ перед запуском. Ветка .143 продолжает иметь полную нативную квалификацию до согласованного снятия поддержки. При смене движка видеть отдельно real engine/Windows эффект. [Фикстуры](../../packaging/windows-update-fixtures.ps1) · [Сценарии](../../packaging/update-cycle.py) |
| Свести Windows setup и ARM к источнику риска | В `windows-package.yml` и `r18-acceptance.yml` сохранить уникальные проверки wheel/ABI, точного пакета, обычного токена, Setup и кэша Velopack. Свести повтор `LocalConsentRoutingTest` и тестов компонентов к точному boundary после сравнения входов. `portable / windows11` — при Launcher, Explorer, нативном System/IPC, окнах или изменении упаковки плюс релизная проверка поддерживаемой среды. | Один обычный x64 end-to-end остаётся в допуске пакета. ARM/x64 emulation, Explorer, UAC, driver и shell сохраняют свой отдельный пробный путь. [Package](../../.github/workflows/windows-package.yml#L93) · [Windows11](../../.github/workflows/r18-acceptance.yml#L131) |
| Очистить отдельные workflow экспериментов | Сохранить входы `installed-module-audit.yml` и `system-diagnostics.yml` как ручные для исследования. В Actions числятся записи `acceptance-277`, `panel-280`, `pr-status`, `result-lab`, `update-download`, `verify-archive`, `pro01-lab` и `pro01-observe`, которых нет в текущем дереве main. Сверить активные ветки и удалить/отключить только завершённые временные workflow после переноса доказательств. Для `pr_status_capture.py`, `pr_switch_capture.py`, `pr_review_capture.py`, `update_download_capture.py`, `update_result_capture.py` оставить потребителя в конкретной диагностике или удалить вместе с закрытым входом. | Утверждения на текущих PR/catalog/update entrypoints, сохранённая история и целевое воспроизведение. GitHub запись `active` сама по себе не доказывает запуск в gate. |

## Визуальные проверки и артефакты

Нативное окно действительно нужно, когда проверяется первый кадр, фокус, клик, системный хоткей, захват рабочего стола, Explorer, DPI/размер, показ поверх приложения или время появления. Снимок нужен для сравнения внешнего вида либо для разбирательства. Видео нужно, когда последовательность событий нельзя проверить скриншотом и трассой. Производитель артефакта отделяется от критерия успеха: короткий state/geometry trace хранится при отказе, локальный контроль кадра остаётся, обязательной записи полного экрана при каждом прогоне нет.

| Поверхность и текущий владелец | В обычном PR | Проверять по риску и удалять рутину |
|---|---|---|
| **Общая оболочка, первый запуск и DPI**. `first-opening`, `dpi`, `desktop / interface`, `control_center_capture.py`, `first_open_windows.py`, `onboarding_visual.py`, `identity_evidence.py`. | Один smoke launch/show/reopen и клавиатурный ввод в установленном/native Windows; как минимум одна проверка реального первого кадра. | Общий UI PR — обе темы на обычном масштабе и один крайний режим (малое окно/высокий DPI), добавлять 125/150% только при отличающемся округлении, масштабировании нескольких экранов или зафиксированной регрессии. Снять повтор общих кадров Desktop и dpi, убрать обязательные MP4 первого открытия и прежнее сравнение #27. Задачи DPI, tray, Explorer и захвата выполняют свой контакт с ОС без записи всего сценария. [Runtime](../../.github/workflows/runtime.yml#L567) · [Desktop](../../.github/workflows/desktop-capture.yml) |
| **Media и Steam**. `media_capture.py`, `media_responsive.py`, `media_latency.py`, `steam_capture.py`. | Backend, права, сохранение, очереди и hotkey. Native Media/Steam UI только при затронутом экране/общем Loader, включая первый кадр, ввод, compose и проверку геометрии. | Объединить снимки Media обычной страницы и DPI в один fixture/state trace. Исключить полный повтор 100/125/150/200 в двух темах; крайний масштаб применять к длинным подписям и popup. Сохранить крупную библиотеку Steam отдельным сценарием виртуализации при её изменении. Убрать выгрузку всех кадров успешного прохода. Один конкретный снимок на визуальное изменение или последний кадр сбоя. [Runtime UI](../../.github/workflows/runtime.yml#L387) |
| **Dot, Daily Briefing и Rich Response**. `dot_visual_capture.py`, `briefing_windows.py`, `response_evidence.py`, `external_overlay_windows.py`, `control_center_capture.py`. | Протокол выдачи, подтверждённый отображённый результат, защита владельца разрешения, проверка реального фокуса/окна при изменении границы. | Выделить видимость и геометрию из видео. Оставить одну каноническую проверку progressive display, ошибок, выбора решения и погашения, а отдельно внешнее приложение для фокуса/поверх окон. Убрать обязательную серию Daily Briefing, автоматические клипы волны, появления, обновления, закрытия, ошибок и прогрессии. Диагностическое видео включать для конкретного отказа фокуса/движения/запоздалого кадра. [Briefing](../../.github/workflows/runtime.yml#L496) · [Response](../../.github/workflows/runtime.yml#L735) |
| **EDGPT HUD и Engineering Command**. `cockpit_windows.py`, `cockpit_visual.py`, `covas_visual.py`, `engineering_visual.py`. | Данные HUD, единицы, неизвестное состояние, запрет перехвата ввода, Win32 hotkey и окно фоновой игры — нативный прогон при затронутом HUD/контракте. | Убрать повторы одинаковых видов разными capture runners, фиксированные сводки старых картинок в новых артефактах и обязательные мульти-DPI галереи Engineering. Для новой визуальной поверхности — несколько сопоставимых состояний и обе темы, для геометрии — минимальный размер и нужный крайний DPI. Отдельная парная диагностика потока на одном runner при ощутимом изменении IPC/отрисовки. [Cockpit workflow](../../.github/workflows/edgpt-cockpit.yml) |
| **Codex, PR Testing, Updater UI и ARM Explorer**. `tests/visual/codex*.py`, `pr_*_capture.py`, `packaging/update-layout.py`, `windows_frame_evidence.py`. | Проверки статуса подключения и отзыва, защищённых шагов, точных пакетов и штатного возврата. В ARM оставить наблюдение реального HWND, PID/creation time и shell gestures там, где затронуты. | Убрать обязательные записи connection/capture, установщика и offscreen макетов при несвязанных PR. Убрать ffmpeg/recorder из обязательных setup путей после выделения assertions. Движение и фокус при реально затронутой функции допускают короткую запись. Живую проверку подписки Codex не подменять видео тестового peer. [Codex steps](../../.github/workflows/runtime.yml#L524) · [ARM recorder](../../.github/workflows/r18-acceptance.yml#L206) |
| **Сравнение с утверждённым дизайном**. `tests/visual/{reference,native,gallery}.py`, JS сценарии и эталоны в docs. | При отсутствии визуальной правки покрытие unchanged UI дают smoke и проверенные контракты. | Для существенного UI изменения сравнить сам продукт с действующим эталоном при одинаковом состоянии и масштабе. Сохранить решение владельца, несколько информативных снимков или короткий trace. Чужой старый baseline и количество PNG не являются критерием. Фиксировать пороги геометрии и итоговые наблюдения, избегать чувствительности к растеризации разных образов. [Профиль UI](../agents/ui-ux.md) |

Технически начать с двух входов в существующих harness: обязательный короткий smoke и явно запрошенный `capture` для выбранного сценария. Разделить логические assertions и запись в одном запуске вместо двух копий теста. Запись включать от начала нужного эпизода только в одноразовой QA среде и с тестовыми данными. Для обычного успеха сохранять компактный результат проверки, для отказа — последние доступные состояния и нужный кадр. Пропущенный capture и упавший UI assertion должны различаться в статусе. В #284 попытка загрузки кадров Dot после Steam добавила второй красный шаг без независимого дефекта Dot. [GitHub job](https://github.com/Troyevv/Marvin/actions/runs/50537909584/job/155939930140)

## Проект требований для AGENTS.md и профильных файлов

В `AGENTS.md` уточнить правила минимально достаточной архитектуры и доказательной разработки:

> Проверяй затронутые пользовательские, системные и публичные контракты пропорционально риску. Для нового поведения или существенного дефекта выбери одну воспроизводимую проверку на самой дешёвой границе, которая наблюдает реальный эффект. Новый тест нужен, если действующий сценарий не ловит важную регрессию. Простой рефакторинг, правка текста или использования существующего механизма могут подтверждаться действующей проверкой или адресной ручной сверкой. Сложные случаи отказа, полномочия, миграции и сохранность данных требуют отдельного доказательства. Устаревший тест или повтор удаляй вместе с объяснением сохранённой гарантии, снятого контракта и обновлением потребителей.

В блоке UI и в `docs/agents/ui-ux.md` (§ качество, §6, §7, §9 и HUD) предлагаемая формулировка:

> При изменении интерфейса проверь в работающем Marvin затронутый пользовательский путь, состояния и конфигурации с отдельным риском. Обе темы нужны при изменении общей поверхности, размеров или токенов. Снимок приложи при существенной правке внешнего вида, сравнении с эталоном или для фиксации дефекта. Запись экрана нужна для непередаваемой одним кадром проблемы движения, фокуса или нативной оболочки. Выбирай минимальное доказательство, которое владелец может проверить. Критерии продуктового качества, утверждённый дизайн и живая приёмка владельца относятся к результату работающего интерфейса.

В `docs/agents/workflow.md` уточнить, что самостоятельное нативное ревью относится к изменённому UI и фактическим рискам, а журналы и артефакты — к выводам, на которых основано решение. В `docs/agents/delivery.md` заменить жёсткий временной показатель наблюдением длительности и повторов, разделить допуск сборки, автоматический Merge Gate и живую приёмку. В `docs/integration/Windows-Updates.md` и `docs/ACCEPTANCE.md` закрепить минимальный поддерживаемый донор, случаи обязательного режима архива и формат коротких миграционных fixtures. [AGENTS.md](../../AGENTS.md) · [Workflow](../agents/workflow.md) · [Delivery](../agents/delivery.md) · [UI](../agents/ui-ux.md)

## Полный каталог по группе риска

Классификация ниже относится к назначению файлов. Статус «оставить» означает сохранить покрытие, а среду и запуск выбирать по контракту. Конкретные действия внутри файлов приведены выше. Сценарии без `test_` включают helpers и генераторы, которые сами по себе не являются независимыми регрессиями.

### Core, Gateway, MCP, IPC и права

Оставить. Правильный протокол, отсутствие эффекта без полномочия, работоспособность локального IPC и безопасное завершение.
- [tests/test_bootstrap.py](../../tests/test_bootstrap.py) · 8
- [tests/test_callback_route.py](../../tests/test_callback_route.py) · 1
- [tests/test_connected.py](../../tests/test_connected.py) · 6
- [tests/test_dev_profiles.py](../../tests/test_dev_profiles.py) · 4
- [tests/test_gateway_listener.py](../../tests/test_gateway_listener.py) · 5
- [tests/test_ipc_wait.py](../../tests/test_ipc_wait.py) · 9
- [tests/test_modular_core.py](../../tests/test_modular_core.py) · 7
- [tests/test_native_approval.py](../../tests/test_native_approval.py) · 5
- [tests/test_operations.py](../../tests/test_operations.py) · 13
- [tests/test_policy_crash.py](../../tests/test_policy_crash.py) · 2
- [tests/test_policy_lifecycle.py](../../tests/test_policy_lifecycle.py) · 6
- [tests/test_policy_versions.py](../../tests/test_policy_versions.py) · 15
- [tests/test_probe.py](../../tests/test_probe.py) · 12
- [tests/test_profile_relaunch.py](../../tests/test_profile_relaunch.py) · 2
- [tests/test_proxy_observer.py](../../tests/test_proxy_observer.py) · 4
- [tests/test_r18_integration.py](../../tests/test_r18_integration.py) · 6
- [tests/test_relaunch_driver.py](../../tests/test_relaunch_driver.py) · 1
- [tests/test_runtime.py](../../tests/test_runtime.py) · 10
- [tests/test_server_policy_compatibility.py](../../tests/test_server_policy_compatibility.py) · 1
- [tests/test_tunnel_client.py](../../tests/test_tunnel_client.py) · 17

### Сохранность данных и Runtime

Оставить. Базовые границы БД, события, очистка и отсутствие потерь. Длинный backend soak — отдельная диагностика.
- [tests/test_backend_shutdown.py](../../tests/test_backend_shutdown.py) · 6
- [tests/test_backend_storage_isolation.py](../../tests/test_backend_storage_isolation.py) · 3
- [tests/test_backend_soak.py](../../tests/test_backend_soak.py) · 5
- [tests/test_observations.py](../../tests/test_observations.py) · 3
- [tests/test_responsiveness.py](../../tests/test_responsiveness.py) · 5
- [tests/test_ui_responsiveness_summary.py](../../tests/test_ui_responsiveness_summary.py) · 3

### Windows System и Desktop

Оставить нативные границы и изоляцию обычного токена. Снизить дубли packaged/source и переносить сценарии редких объёмов и драйверов.
- [tests/test_capture_click.py](../../tests/test_capture_click.py) · 1
- [tests/test_capture_exit.py](../../tests/test_capture_exit.py) · 1
- [tests/test_components.py](../../tests/test_components.py) · 6
- [tests/test_desktop_capture.py](../../tests/test_desktop_capture.py) · 12
- [tests/test_desktop_catalogue.py](../../tests/test_desktop_catalogue.py) · 5
- [tests/test_desktop_visual_geometry.py](../../tests/test_desktop_visual_geometry.py) · 1
- [tests/test_file_analysis_acceptance.py](../../tests/test_file_analysis_acceptance.py) · 6
- [tests/test_file_analysis_security.py](../../tests/test_file_analysis_security.py) · 11
- [tests/test_file_analytics.py](../../tests/test_file_analytics.py) · 36
- [tests/test_file_analytics_migration.py](../../tests/test_file_analytics_migration.py) · 11
- [tests/test_frame_target.py](../../tests/test_frame_target.py) · 3
- [tests/test_local_admin_analysis.py](../../tests/test_local_admin_analysis.py) · 5
- [tests/test_native_directory_scan.py](../../tests/test_native_directory_scan.py) · 9
- [tests/test_native_file_snapshot.py](../../tests/test_native_file_snapshot.py) · 8
- [tests/test_snapshot_visibility.py](../../tests/test_snapshot_visibility.py) · 26
- [tests/test_snapshot_visibility_windows.py](../../tests/test_snapshot_visibility_windows.py) · 8
- [tests/test_system_commands.py](../../tests/test_system_commands.py) · 28
- [tests/test_system_diagnostics.py](../../tests/test_system_diagnostics.py) · 32
- [tests/test_system_files.py](../../tests/test_system_files.py) · 35
- [tests/test_system_lifecycle.py](../../tests/test_system_lifecycle.py) · 8
- [tests/test_system_scan_cost.py](../../tests/test_system_scan_cost.py) · 10
- [tests/test_volume_history.py](../../tests/test_volume_history.py) · 9

### Поставка, установленный Marvin и PR Testing

Оставить достоверность пакета и реальное восстановление. Исправить жизненный цикл квитанций и проверить старые форматы небольшими fixtures.
- [tests/test_pr_launch.py](../../tests/test_pr_launch.py) · 11
- [tests/test_pr_preparation.py](../../tests/test_pr_preparation.py) · 14
- [tests/test_pr_reviews.py](../../tests/test_pr_reviews.py) · 8
- [tests/test_pr_testing.py](../../tests/test_pr_testing.py) · 29
- [tests/test_release_history.py](../../tests/test_release_history.py) · 6
- [tests/test_update_result.py](../../tests/test_update_result.py) · 6
- [tests/test_update_visibility.py](../../tests/test_update_visibility.py) · 15
- [tests/test_windows_release.py](../../tests/test_windows_release.py) · 16
- [tests/test_windows_updates.py](../../tests/test_windows_updates.py) · 32

### Нативный UI, первый запуск и Rich Response

Оставить пользовательский путь, исправить ожидание состояния и убрать повторные визуальные артефакты.
- [tests/test_control_center.py](../../tests/test_control_center.py) · 3
- [tests/test_decision_geometry.py](../../tests/test_decision_geometry.py) · 3
- [tests/test_module_controls.py](../../tests/test_module_controls.py) · 1
- [tests/test_onboarding.py](../../tests/test_onboarding.py) · 14
- [tests/test_overlay_geometry.py](../../tests/test_overlay_geometry.py) · 1
- [tests/test_pets.py](../../tests/test_pets.py) · 9
- [tests/test_popup_placement.py](../../tests/test_popup_placement.py) · 1
- [tests/test_rich_response.py](../../tests/test_rich_response.py) · 4
- [tests/test_startup_landing.py](../../tests/test_startup_landing.py) · 1
- [tests/test_ui_navigation.py](../../tests/test_ui_navigation.py) · 2

### Dot и Codex

Оставить отказ/отзыв, каналы, квитанции и протокол. Исправить UI, общую фикстуру для lease/restart/expiry и часы.
- [tests/test_codex.py](../../tests/test_codex.py) · 20
- [tests/test_codex_route_wire.py](../../tests/test_codex_route_wire.py) · 2
- [tests/test_discoveries.py](../../tests/test_discoveries.py) · 4
- [tests/test_dot.py](../../tests/test_dot.py) · 33
- [tests/test_dot_channel_registration.py](../../tests/test_dot_channel_registration.py) · 12
- [tests/test_dot_companion.py](../../tests/test_dot_companion.py) · 1
- [tests/test_dot_dev_profiles.py](../../tests/test_dot_dev_profiles.py) · 1
- [tests/test_dot_file_analysis.py](../../tests/test_dot_file_analysis.py) · 15
- [tests/test_dot_lifecycle.py](../../tests/test_dot_lifecycle.py) · 25
- [tests/test_dot_local_monitor.py](../../tests/test_dot_local_monitor.py) · 1
- [tests/test_dot_permission_contention.py](../../tests/test_dot_permission_contention.py) · 1
- [tests/test_dot_runtime.py](../../tests/test_dot_runtime.py) · 3
- [tests/test_dot_ui.py](../../tests/test_dot_ui.py) · 3
- [tests/test_proactive.py](../../tests/test_proactive.py) · 28

### EDGPT, журнал и HUD

Оставить проекции, разделение мира/персонажа, импорт, нативный ввод и поведение HUD. Убрать повторные галереи.
- [tests/test_edgpt.py](../../tests/test_edgpt.py) · 16
- [tests/test_edgpt_atlas.py](../../tests/test_edgpt_atlas.py) · 7
- [tests/test_edgpt_cockpit.py](../../tests/test_edgpt_cockpit.py) · 29
- [tests/test_edgpt_continuity.py](../../tests/test_edgpt_continuity.py) · 14
- [tests/test_edgpt_engineering.py](../../tests/test_edgpt_engineering.py) · 15
- [tests/test_edgpt_expedition.py](../../tests/test_edgpt_expedition.py) · 12
- [tests/test_edgpt_library.py](../../tests/test_edgpt_library.py) · 5
- [tests/test_edgpt_queries.py](../../tests/test_edgpt_queries.py) · 24
- [tests/test_edgpt_science.py](../../tests/test_edgpt_science.py) · 10
- [tests/test_edgpt_session_events.py](../../tests/test_edgpt_session_events.py) · 19
- [tests/test_edgpt_stations.py](../../tests/test_edgpt_stations.py) · 11
- [tests/test_edgpt_surface.py](../../tests/test_edgpt_surface.py) · 17
- [tests/test_flight_host.py](../../tests/test_flight_host.py) · 1
- [tests/test_flight_hotkey_settings.py](../../tests/test_flight_hotkey_settings.py) · 4
- [tests/test_flight_input.py](../../tests/test_flight_input.py) · 25
- [tests/test_flight_state.py](../../tests/test_flight_state.py) · 13
- [tests/test_game_projections.py](../../tests/test_game_projections.py) · 12

### Media и Steam

Оставить разрешения, кешированные пользовательские функции, hotkeys и очистку, объединить повторяющиеся сценарии и фикстуры.
- [tests/test_media.py](../../tests/test_media.py) · 23
- [tests/test_media_ui.py](../../tests/test_media_ui.py) · 5
- [tests/test_steam.py](../../tests/test_steam.py) · 56
- [tests/test_steam_performance_data.py](../../tests/test_steam_performance_data.py) · 10
- [tests/test_steam_stabilization.py](../../tests/test_steam_stabilization.py) · 17
- [tests/test_steam_user_experience.py](../../tests/test_steam_user_experience.py) · 17

### Исследовательский прототип P5

Вынести или удалить из общей discovery вместе с синтетическим harness после решения по статусу эксперимента.
- [tests/test_p5_probe.py](../../tests/test_p5_probe.py) · 2

### Server: права и исполнение

Оставить контроль на реальной операционной границе, scoped credentials, отзыв, отказ root и восстановление.
- [tests/server/test_credentials.py](../../tests/server/test_credentials.py) · 14
- [tests/server/test_guard.py](../../tests/server/test_guard.py) · 8
- [tests/server/test_linux_protected.py](../../tests/server/test_linux_protected.py) · 5
- [tests/server/test_linux_read_mcp.py](../../tests/server/test_linux_read_mcp.py) · 5
- [tests/server/test_linux_read_sources.py](../../tests/server/test_linux_read_sources.py) · 9
- [tests/server/test_policy.py](../../tests/server/test_policy.py) · 10
- [tests/server/test_providers.py](../../tests/server/test_providers.py) · 10
- [tests/server/test_revocation.py](../../tests/server/test_revocation.py) · 7
- [tests/server/test_root.py](../../tests/server/test_root.py) · 8
- [tests/server/test_server_operations.py](../../tests/server/test_server_operations.py) · 11
- [tests/server/test_shell.py](../../tests/server/test_shell.py) · 6

### Server: поставка, подключение и восстановление

Оставить headless wheel, MCP, установку/изоляцию и восстановление. Дублированные assertions свести между похожими вызовами.
- [tests/server/test_deployment.py](../../tests/server/test_deployment.py) · 17
- [tests/server/test_headless.py](../../tests/server/test_headless.py) · 14
- [tests/server/test_initial_setup.py](../../tests/server/test_initial_setup.py) · 4
- [tests/server/test_link.py](../../tests/server/test_link.py) · 7
- [tests/server/test_metadata.py](../../tests/server/test_metadata.py) · 6
- [tests/server/test_recovery.py](../../tests/server/test_recovery.py) · 14
- [tests/server/test_transport.py](../../tests/server/test_transport.py) · 10
- [tests/server/test_wheel.py](../../tests/server/test_wheel.py) · 2

### Server: n8n и резервные копии

Оставить логику политик и интеграцию по риску затронутого Server. Реальный Docker/внешний сервис и расширенный жизненный цикл запускать при соответствующей правке или релизе.
- [tests/server/test_n8n_catalogue.py](../../tests/server/test_n8n_catalogue.py) · 18
- [tests/server/test_n8n_change.py](../../tests/server/test_n8n_change.py) · 12
- [tests/server/test_n8n_docker.py](../../tests/server/test_n8n_docker.py) · 1
- [tests/server/test_n8n_examples.py](../../tests/server/test_n8n_examples.py) · 8
- [tests/server/test_n8n_execution.py](../../tests/server/test_n8n_execution.py) · 41
- [tests/server/test_n8n_in_place.py](../../tests/server/test_n8n_in_place.py) · 7
- [tests/server/test_n8n_management.py](../../tests/server/test_n8n_management.py) · 10
- [tests/server/test_n8n_manifest.py](../../tests/server/test_n8n_manifest.py) · 8
- [tests/server/test_n8n_mcp.py](../../tests/server/test_n8n_mcp.py) · 14
- [tests/server/test_n8n_publication.py](../../tests/server/test_n8n_publication.py) · 11
- [tests/server/test_n8n_registration.py](../../tests/server/test_n8n_registration.py) · 15
- [tests/server/test_n8n_runtime.py](../../tests/server/test_n8n_runtime.py) · 9
- [tests/server/test_workflow_restore.py](../../tests/server/test_workflow_restore.py) · 16

### Транспорт, обычный Windows токен, IPC и фикстуры пакета

Оставить потребителей сценариев в штатных точках входа, использовать один источник изоляции.
- [tests/codex_standard_windows.ps1](../../tests/codex_standard_windows.ps1)
- [tests/codex_stdio_fixture.py](../../tests/codex_stdio_fixture.py)
- [tests/desktop_openssh.py](../../tests/desktop_openssh.py)
- [tests/desktop_server_ssh.py](../../tests/desktop_server_ssh.py)
- [tests/dot_receipt_peer.py](../../tests/dot_receipt_peer.py)
- [tests/frame_target.py](../../tests/frame_target.py)
- [tests/installed_sensor_component.py](../../tests/installed_sensor_component.py)
- [tests/installed_system_account.ps1](../../tests/installed_system_account.ps1)
- [tests/proxy_observer.py](../../tests/proxy_observer.py)
- [tests/release_history_fixture.py](../../tests/release_history_fixture.py)
- [tests/snapshot_fixture.py](../../tests/snapshot_fixture.py)
- [tests/system_standard_windows.ps1](../../tests/system_standard_windows.ps1)
- [tests/tunnel_loopback.py](../../tests/tunnel_loopback.py)

### Установленный Marvin, приёмка и миграция старых политик

Оставить компактный штатный цикл и проверку восстановления. Исторический ряд и лабораторные записи — по риску. Проверить потребителя временных capture перед удалением.
- [tests/component_acceptance.py](../../tests/component_acceptance.py)
- [tests/first_open_windows.py](../../tests/first_open_windows.py)
- [tests/installed_module_audit.py](../../tests/installed_module_audit.py)
- [tests/policy_branch_switch.py](../../tests/policy_branch_switch.py)
- [tests/pr_review_capture.py](../../tests/pr_review_capture.py)
- [tests/pr_session_cycle.py](../../tests/pr_session_cycle.py)
- [tests/pr_status_capture.py](../../tests/pr_status_capture.py)
- [tests/pr_switch_capture.py](../../tests/pr_switch_capture.py)
- [tests/profile_relaunch.py](../../tests/profile_relaunch.py)
- [tests/release_history_capture.py](../../tests/release_history_capture.py)
- [tests/runner_journal.py](../../tests/runner_journal.py)
- [tests/update_download_capture.py](../../tests/update_download_capture.py)
- [tests/update_result_capture.py](../../tests/update_result_capture.py)

### System/EDGPT проверки на реальных данных и платформе

Оставить адресную платформенную приёмку и отдельный CTest. Сценарии большого объёма — при изменении соответствующего контура.
- [tests/audit_edgpt.py](../../tests/audit_edgpt.py)
- [tests/file_analysis_acceptance.py](../../tests/file_analysis_acceptance.py)
- [tests/native_snapshot_windows.py](../../tests/native_snapshot_windows.py)
- [tests/system_volume_acceptance.py](../../tests/system_volume_acceptance.py)
- [tests/verify_edgpt_archive.py](../../tests/verify_edgpt_archive.py)
- [tests/desktop_cursor.py](../../tests/desktop_cursor.py)
- [tests/desktop_marker.py](../../tests/desktop_marker.py)
- [tests/desktop_server_capture.py](../../tests/desktop_server_capture.py)
- [tests/desktop_windows.py](../../tests/desktop_windows.py)

### Нативные визуальные UI проверки и генераторы

Исправить flaky и оставить малые целевые утверждения. Снимки, видео и широкие наборы запускать по запросу или риску визуального изменения.
- [tests/briefing_windows.py](../../tests/briefing_windows.py)
- [tests/cockpit_visual.py](../../tests/cockpit_visual.py)
- [tests/cockpit_windows.py](../../tests/cockpit_windows.py)
- [tests/control_center_capture.py](../../tests/control_center_capture.py)
- [tests/covas_hotkey_windows.py](../../tests/covas_hotkey_windows.py)
- [tests/covas_visual.py](../../tests/covas_visual.py)
- [tests/desktop_visual.py](../../tests/desktop_visual.py)
- [tests/dot_activity_capture.py](../../tests/dot_activity_capture.py)
- [tests/dot_companion_evidence.py](../../tests/dot_companion_evidence.py)
- [tests/dot_http_evidence.py](../../tests/dot_http_evidence.py)
- [tests/dot_reply_desktop.py](../../tests/dot_reply_desktop.py)
- [tests/dot_rich_evidence.py](../../tests/dot_rich_evidence.py)
- [tests/dot_visual_capture.py](../../tests/dot_visual_capture.py)
- [tests/edgpt_sources_capture.py](../../tests/edgpt_sources_capture.py)
- [tests/engineering_visual.py](../../tests/engineering_visual.py)
- [tests/external_overlay_windows.py](../../tests/external_overlay_windows.py)
- [tests/identity_evidence.py](../../tests/identity_evidence.py)
- [tests/media_capture.py](../../tests/media_capture.py)
- [tests/media_responsive.py](../../tests/media_responsive.py)
- [tests/onboarding_visual.py](../../tests/onboarding_visual.py)
- [tests/pets_panel.py](../../tests/pets_panel.py)
- [tests/proactive_windows_capture.py](../../tests/proactive_windows_capture.py)
- [tests/response_evidence.py](../../tests/response_evidence.py)
- [tests/steam_capture.py](../../tests/steam_capture.py)
- [tests/system_lifecycle_visual.py](../../tests/system_lifecycle_visual.py)
- [tests/system_scan_panel.py](../../tests/system_scan_panel.py)
- [tests/windows_frame_evidence.py](../../tests/windows_frame_evidence.py)

### Профилирование, генерация ресурсов и лаборатории

Адресный ручной запуск. Снять имитационные perf и исторические baselines с общего gate, сохранить повторяемый измеритель, если он ещё используется.
- [tests/backend_soak.py](../../tests/backend_soak.py)
- [tests/covas_performance.py](../../tests/covas_performance.py)
- [tests/covas_pointer_load.py](../../tests/covas_pointer_load.py)
- [tests/encyclopedia_perf.py](../../tests/encyclopedia_perf.py)
- [tests/expedition_perf.py](../../tests/expedition_perf.py)
- [tests/installed_system_cost.py](../../tests/installed_system_cost.py)
- [tests/media_grain.py](../../tests/media_grain.py)
- [tests/media_latency.py](../../tests/media_latency.py)
- [tests/p5_probe.py](../../tests/p5_probe.py)
- [tests/panel_stall_probe.py](../../tests/panel_stall_probe.py)
- [tests/pets_measure.py](../../tests/pets_measure.py)
- [tests/science_perf.py](../../tests/science_perf.py)
- [tests/steam_benchmark.py](../../tests/steam_benchmark.py)
- [tests/steam_isolated.py](../../tests/steam_isolated.py)
- [tests/surface_perf.py](../../tests/surface_perf.py)
- [tests/surface_photo_perf.py](../../tests/surface_photo_perf.py)
- [tests/ui_responsiveness_gpu.ps1](../../tests/ui_responsiveness_gpu.ps1)
- [tests/ui_responsiveness_probe.py](../../tests/ui_responsiveness_probe.py)
- [tests/ui_responsiveness_summary.py](../../tests/ui_responsiveness_summary.py)

### Server прототипы/приёмка вне discovery

Адресные. Реальный профиль владельца остаётся отдельной приёмкой.
- [tests/server/profile_n8n_registration.py](../../tests/server/profile_n8n_registration.py)
- [tests/server/review_site_probe.py](../../tests/server/review_site_probe.py)

### Визуальный стенд и файлы данных

Сохранить общие fixtures, которые читают проверки. Генераторы визуальных сравнений включать для затронутых поверхностей.
- [tests/fixtures/edgpt/extended-mechanics.json](../../tests/fixtures/edgpt/extended-mechanics.json)
- [tests/fixtures/tunnel-86436c6.py.txt](../../tests/fixtures/tunnel-86436c6.py.txt)
- [tests/visual/codex.py](../../tests/visual/codex.py)
- [tests/visual/codex_connection.py](../../tests/visual/codex_connection.py)
- [tests/visual/gallery.py](../../tests/visual/gallery.py)
- [tests/visual/native.py](../../tests/visual/native.py)
- [tests/visual/observations.js](../../tests/visual/observations.js)
- [tests/visual/reference.py](../../tests/visual/reference.py)
- [tests/visual/scenarios.json](../../tests/visual/scenarios.json)
- [tests/visual/surfaces.js](../../tests/visual/surfaces.js)

### Тесты инфраструктуры CI

Оставить доверие к пакету, правилу выбора, итоговому статусу и отмене. Снять исторические показатели и точную форму YAML, объединить fixtures после упрощения.
- [ci/test_candidate.py](../../ci/test_candidate.py) · 7
- [ci/test_pr_base.py](../../ci/test_pr_base.py) · 4
- [ci/test_pr_scope.py](../../ci/test_pr_scope.py) · 10
- [ci/test_release_gate.py](../../ci/test_release_gate.py) · 5
- [ci/test_shadow.py](../../ci/test_shadow.py) · 12
- [ci/test_suite.py](../../ci/test_suite.py) · 7
- [ci/test_timing.py](../../ci/test_timing.py) · 4

### Нативный CTest

Оставить Windows churn/UTF-16 prefix и независимый Linux oracle при изменениях нативного ядра и ABI.
- [native/system-directory-scan/tests/churn.cpp](../../native/system-directory-scan/tests/churn.cpp)
- [native/system-directory-scan/tests/prefix.cpp](../../native/system-directory-scan/tests/prefix.cpp)
- [native/system-directory-scan/tests/snapshot_store.cpp](../../native/system-directory-scan/tests/snapshot_store.cpp)

## Сборочные, нативные и сервисные точки входа

| Вход | Роль после реорганизации |
|---|---|
| `runtime.yml` | Минимальный план, целевой runtime, изолированный Server, Windows boundary, итоговая проверка. Убрать исторические hardcoded PR и массовое доказательное видео. |
| `windows-package.yml` | Источник точного комплекта и минимальный package/candidate validation. Повторно передаётся по ID, сборка начинается снова при смене входов. |
| `r18-acceptance.yml` | Acceptance Gate получает часть Setup/Portable. System/RAM, consent и ARM остаются отдельными проверками по риску. |
| `windows-updates.yml` | Короткий установленный цикл при изменении updater/profile/packaging и проверенная нативная квалификация архивного перехода по необходимости. |
| `windows-release.yml` | Доверенная сборка, smoke, обязательная проверка поставки и отдельная публикация. Сохранить `mode=full` при отсутствии переносимого доказательства. |
| `desktop-capture.yml`, `edgpt-cockpit.yml` | Дешёвые нативные assertions выбранной области плюс исполняемые отдельно визуальные и длительные сценарии. |
| `installed-module-audit.yml`, `system-diagnostics.yml` | Ручной контроль установленной системы и диагностика ОС, включая режим с согласованным журналом и данными испытания. |

Вне `tests/` сохранить `ci/installed_candidate.py`, `packaging/acceptance-start.py`, `packaging/windows-smoke.py`, `packaging/windows-acceptance.ps1`, `packaging/check-wheel.py` и `packaging/update-shortcuts.py` за разными проверяемыми эффектами: целостность, загрузка установленного runtime, пакетные импорты, Win32 ярлыки и сам факт пользовательского запуска. `packaging/directory-scan-wheel.py` запускает выбранные CTest, а `runtime.yml` — Linux oracle RAM store. `packaging/update-copy-benchmark.py` и `packaging/ipc-qa/{experiment,probe,worker}.py` уже доступны как ручные измерения. Удалять их из сопровождаемого набора после решения о владельце сценария, не смешивая их статистику с обычным CI. `ci/analysis-test-account.ps1` и `ci/ordinary.py` обеспечивают разные формы токена. Общую подготовку можно объединить только с сохранением Windows account, HKCU и DPAPI в установленном сценарии. [Windows install](../../.github/workflows/windows-updates.yml) · [Нативный wheel](../../packaging/directory-scan-wheel.py) · [Обычный токен](../../ci/analysis-test-account.ps1)
