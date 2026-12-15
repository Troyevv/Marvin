# Marvin Steam — стабилизация по независимому аудиту

Дата: 16.12.2026. Статус: **Draft; не готово к слиянию и пользовательская приёмка не завершена**.

## Ревизия и границы

- Исходный PR: [#245](https://github.com/Troyevv/Marvin/pull/245), OPEN/Draft, не объединён при повторной проверке.
- База исходников: `eabfcc7eada20649e8631b5601fa02961c8864c6`, ветка `feat/steam-ui-ux`.
- Отдельная ветка исправлений: `claude/steam-stabilization`; [Draft PR #256](https://github.com/Troyevv/Marvin/pull/256), base — `feat/steam-ui-ux`, чтобы diff не включал весь исходный UI-PR повторно.
- Коммит реализации и проверенного исходного дерева: `5c2cc02a15aff1cc7468a527971b8d3269d63555`; позднее дополнительно исправлен lifecycle только capture-harness, добавлены доказательства/release notes/отчёт. Продуктовые `src` и unit-тесты не изменились.
- Исходная ветка #245, main и чужие рабочие копии не менялись.
- [Независимый аудит](independent-audit.md), оригинал `C:\ClaudeTest\MARVIN_STEAM_AUDIT.md`, SHA-256 `7a3973091e6d34ac79b69dc7fcdbf7f724b25f2029a5c4f37a4cf12f6a7c7740`.
- Windows 11, Python 3.12 из отдельного окружения, SQLite WAL/FULL. Все профили, БД и HTTP-ответы синтетические. Steam/NBK/CDN не вызывались. Реальные ключи, токены и пользовательские хранилища не читались.

## Исправления и решения

| ID | Причина | Решение | Доказательство |
|---|---|---|---|
| ST-001 | Отмена `to_thread` освобождала semaphore до завершения блокирующего HTTP | Отменяемый HTTPX AsyncClient/stream; host slot удерживается до закрытия response/client. Активные request tasks учитываются при Stop/configure. TLS-подготовка и DPAPI остаются вне loop; повторная проверка профиля и pacing выполняются непосредственно перед HTTP, после TLS-подготовки | Отмена двух активных запросов; настоящий HTTPX MockTransport/AsyncByteStream закрывается при Stop; отмена ожидающего слота; join SQLite worker и rollback устаревшего результата |
| ST-002 | Любой non-200, включая 404 отдельной игры, становился `offline` всего host | Явная область отказа resource/source/account/host. 404/прочие обычные 4xx не меняют host budget и не замедляют общий adaptive pace. 401/403, 429, 5xx сохраняют соответствующую семантику | 404 → успешное обновление соседней игры; матрица HTTP-кодов, Retry-After, источник остаётся unverified, а не подтверждённо пустым |
| ST-003 | Global retention DELETE выполнялся на каждом Store snapshot | Миграция v1→v2: индекс `prices(last_seen)` и singleton deadline в таблице `maintenance`. Очистка вызывается существующим collector, не чаще раза в сутки, вне per-app snapshot/outbox транзакции | EXPLAIN использует индекс; SQL trace: 0 global DELETE на snapshot; миграция/backup/отказ downgrade/ежедневная очистка; сравнение VM-шагов |
| ST-004 | QML сохранял старые строки и старый cursor независимо от backend-фильтра | В приватном panel-refresh передаются `focus` и все `shown`; backend после прав/фильтров возвращает authoritative `order` загруженных строк, `total`, `has_more`. QML собирает строки в этом порядке, удаляет исключённые, сохраняет подходящие offscreen. Старый cursor не переносится | Production backend command + actual JS `accept` в QJSEngine: исключённая строка удаляется; offscreen остаётся; следующая страница доступна даже при одной оставшейся незагруженной игре |

Публичные MCP-схемы и страны витрины не расширяются. Дополнительные panel-поля не выдаются MCP-клиентам. Старые ответы отбрасываются существующей проверкой ticket в `onFinished`; новый запрос заменяет pending ticket того же ключа. Ответы с прежним фильтром не должны заменять новый результат. Положение списка сохраняется существующим механизмом contentY; точное сохранение клавиатурного фокуса/scroll-anchor после удаления строки требует нативной ручной приёмки.

Новых зависимостей, сервисов, процессов, пользовательских настроек и обходов квоты нет. Рассмотренный вариант «флаг отмены blocking worker» отвергнут: он не прекращает активный HTTP. Для retention один индекс без переноса DELETE также недостаточен. Deadline хранится в той же Steam DB, чтобы частые перезапуски не возвращали очистку в hot path. Возможна задержка удаления истёкшей истории до суток плюс время остановки модуля; срок свежести котировок не изменён.

Отменённая coroutine ждёт уже начатую ограниченную SQLite-транзакцию: транзакция не может быть прервана отменой Python task. Смена connection/Stop делает результат устаревшим и откатывает запись. Если отмена происходит после принятия транзакции без смены профиля, локальный commit может завершиться; exactly-once отмена внешнего эффекта не обещается.

## Регрессии и применимые проверки

- Пять одинаковых регрессионных тестов на базовых исходниках: **5 ожидаемых failures**, включая раздельные backend/QML доказательства ST-004. Исходники baseline не исправлялись; добавлен только файл новых тестов.
- После исправлений: **14/14** новых тестов, включая деньги/квоту/миграцию/отмену SQLite.
- Расширенный финальный прогон: **81 passed**, Steam, R1.8-интеграция, Runtime, модульный Core и закрытие IPC на границе wait, включая 14 новых регрессий и join SQLite.
- Изменённая CI-маршрутизация: **9/9 passed**. Новый набор подключён к Steam и UI-профилю, потребитель Dot сохранён.
- Полный локальный набор CI-harness: один error — Linux-ориентированный subprocess `python3` отсутствует в Windows (exit 9009), не продуктовая проверка. Не объявляется зелёным.
- Ранние запуски: неверные имена `test_storage`/`test_ipc` дали ImportError; исправлены команды. Windows spawn выявил отсутствие main guard в изолированном runner; зависший собственный прогон остановлен, runner исправлен, cross-process revocation затем прошёл. IPC reconnect через отдельный Python subprocess не засчитан: проект не установлен в окружение, дочерний процесс не наследует внедрение src в sys.path. Закрытие IPC и R1.8-путь проверены отдельно.
- Архив baseline до исправления, логи, JSON и выбранные кадры находятся рядом в этом каталоге. Неуспешные попытки не подменяются повторным зелёным результатом.

## Производительность: что измерено

[До](benchmark-before.json) · [После](benchmark-after.json). Скрипт: `tests/steam_benchmark.py`, запуск через `tests/steam_isolated.py`.

Это **реальное wall-clock измерение локальной обработки синтетических snapshots и read-проекций**, не end-to-end Steam sync. HTTP=0, сетевой параллелизм/ретраи в этих JSON неприменимы. Часы не ускоряются, `INTERVAL` и квота не патчатся. По 15 read-запросов на сценарий, одна серия на ревизию; p95 — эмпирический порядковый статистик, не стабильный SLA. Сравнение последовательное, но машина не выделенная; небольшие различия могут быть шумом. Peak RSS — максимум всего процесса, а не прирост конкретной операции.

Сценарии: cold — последовательный apply N Store snapshots; warm — повторные чтения и production `pending` без новых snapshots; partial_error — повторная обработка с ресурсным отказом для 10% игр. Во всех случаях реальные SQLite-транзакции WAL/FULL, production нормализация и backend command. Warm Store queue=0; partial-error queue=N/10. Это проверка reuse очереди, **не измеренный network cache hit ratio**.

| Игр | Cold apply до, с | После, с | Warm read после p50/p95, мс | Retention DELETE на cold до→после | VM-шаги retention на 30N строках до→после |
|---:|---:|---:|---:|---:|---:|
|100|0.076|0.086|7.60 / 7.74|100→0|12 008→13|
|500|0.392|0.393|35.28 / 52.69|500→0|60 008→13|
|1000|0.771|0.772|70.87 / 88.15|1000→0|120 008→13|
|2000|1.591|1.504|159.84 / 161.51|2000→0|240 008→13|

Не заявляется кратное ускорение полного sync: HTTP pacing остаётся главным нижним пределом. CPU, peak RSS, SQL statement counts/time, lock-wait p95, asyncio heartbeat p95/max и время первого snapshot сохранены в JSON для каждого размера/сценария. SQL time включает работу функции под Store lock, не только sqlite VM. Lock wait измерен в одиночном benchmark-процессе, не под продуктивной конкуренцией. Heartbeat — отзывчивость asyncio, не Qt FPS. Время первого snapshot не означает время первой полезной картинки с удалённого Steam.

Отдельный retention probe заполняет 30 реальных ценовых наблюдений на игру, затем выполняет DELETE с пустым диапазоном истечения. Он показывает стоимость поиска, не стоимость удаления большого числа реально истёкших строк. Baseline EXPLAIN: `SCAN prices`; после: `SEARCH prices USING INDEX prices_retention (last_seen<?)`.

## Сеть, пределы и планирование

Лимит **3000 попыток/host/day не менялся**. Production `reserve` проверен до 3001-й Web-попытки; она отложена до следующего дня, Store host независим. Параллелизм ≤2/host, FIFO/adaptive pacing/coalescing проверяются синтетическими транспортными тестами; это не измерение серверной квоты Steam. Existing large population test: 244 owned + 124 wishlist (1 overlap), 857 синтетических HTTP-boundary вызовов; warm повтор не дублирует обработку. Его нулевой interval предназначен только для unit-проверки состава запросов, не используется как доказательство времени сети.

Расчёт для N owned, достижения у всех игр, холодные schema+progress, без wishlist/news/FX: Web=1+2N, Store=N; с отдельной wishlist ещё +1 Web и Store для уникальных желаемых. Warm до TTL и без изменений: новых Store/schema/progress=0. Background news добавляет собственные запросы и расходует тот же Web budget.

| Игр | Cold Web минимум | Store | Теоретический pacing floor, с | Укладывается в 3000 Web/day? |
|---:|---:|---:|---:|---|
|100|201|100|≈50|Да, без конкурирующих запросов|
|500|1001|500|≈250|Да, без конкурирующих запросов|
|1000|2001|1000|≈500|Да, без конкурирующих запросов|
|2000|4001|2000|≈1000, но квота ограничивает раньше|Нет|

Это **расчёт**, не benchmark. Floor=web 0.25 с / store 0.5 с после адаптации, без RTT, начальных интервалов, ошибок, очереди и БД. Для 2000 игр полный cold pass с прогрессом всех игр может занимать несколько quota days; UI обязан показывать partial/deferred и продолжение. Решение не повышает бюджет и не скрывает этот предел. Время cold/warm/partial sync по реальной сети, p50/p95 внешнего latency, retry rate и HTTP cache hit ratio не измерены из-за запрета реального Steam API; production-SLA не заявляется.

## Цены, история и RUB

Автотесты покрывают minor units KZT/EUR/USD/JPY, JPY scale=0, скидку, неизвестную reference/discount, free без ложной нулевой цены, Store success=false, currency mismatch, смену региона без склейки валют, повторное наблюдение/сжатие, минимум внутри compressed run, 0/1/несколько реальных checks, TTL NBK и отличие даты Казахстана от UTC, опциональную display estimate, replay/idempotency событий и восстановление outbox.

RU/RUB **не поддерживается как страна Steam Store** в исходном контракте; это ограничение не маскируется. RUB здесь — только явно обозначенная оценка KZT по NBK/ручному курсу, не фактическая цена RU и не сумма списания. Profile с country=RU отвергается тестом. Реальные региональные котировки не проверялись.

## Windows / QML / пользовательская приёмка

- Windows offscreen/software Qt: полный существующий capture-сценарий прошёл в MARVIN и COVAS, включая компактные 470×350, библиотеку, wishlist, историю, достижения, настройки и состояния ошибок. Выбранные PNG просмотрены; синтетические изображения/названия не являются настоящей библиотекой.
- Нативный `QT_QPA_PLATFORM=windows`: полный синтетический capture в **MARVIN и COVAS прошёл** (35.39/35.25 с, CPU 4.48/4.23 с), включая обычные 1920×1080 и компактные 470×350 сценарии. Нативные кадры просмотрены. Это настоящий Windows Qt, но IPC-получатель и данные синтетические, не установленный Runtime/PR Testing.
- Сохранены неуспешные попытки: постоянный unittest Runner в Qt-потоке приводил к pending panel requests после WishlistEnd. Неизменённый baseline прошёл UI-путь (с прежней ошибкой cleanup). Перенос создания cleanup Runner только в конец capture восстановил исходный lifecycle UI: обе нативные темы прошли без ошибки очистки; timeouts/assertions не расширялись. Это исправление собственного capture-harness, не новое неподтверждённое обвинение продуктового кода.
- На нативном кадре присутствует предупреждение о занятом системном hotkey; изменение системных hotkey не предпринималось.
- Полный installer/bundle, установленный PR Testing, reboot, обновление пользовательского профиля и решение владельца **не проверены**. Отдельную Windows-сборку не выдаём: отсутствует проверенный bundle/MSI этой ветки; `cmake`, `ctest`, `cl`, `pwsh` не доступны в PATH, а wheel hook требует CMake/CTest и Windows compiler. Глобальные инструменты не устанавливались. GitHub CI может предоставить артефакт после успешной сборки.

### Следующий обязательный сценарий владельцу

1. Не сливать этот Draft. Дождаться продуктового CI и подписанного тестового комплекта с совпадающим SHA. Запустить через PR Testing установленного Marvin в отдельном тестовом профиле, без копирования настоящих Steam ключей/истории. Автоматические доставки из тестовой копии оставить выключенными.
2. В синтетическом capture-профиле обе темы/обычный и компактный размеры: загрузить >18 library и >14 wishlist строк; прокрутить; во время population изменить жанр/скидку; обновить focus. Исключённые игры исчезают, подходящие offscreen сохраняются, порядок backend соблюдён, дублей нет, «Ещё игры» остаётся до исчерпания данных.
3. Быстро сменить поиск/фильтр/сортировку во время ответа: старый ticket не меняет новую выборку. Проверить клавиатурный focus и scroll после удаления текущей/предыдущей строки, а также selection wishlist/history.
4. Два задержанных синтетических HTTP, Cancel, новая команда: ≤2 активных потока; Stop/start, смена профиля/ключа/региона и отзыв прав не оставляют HTTP и не записывают устаревший snapshot. Проверить localhost IPC reconnect.
5. 404 одной игры не мешает соседней; 429+Retry-After, 503/timeout и исчерпание daily budget показывают корректный partial/deferred, без дополнительных скрытых запросов.
6. На синтетической копии v1 проверить backup→v2→restart→restore; история и валюты не смешиваются, outbox не переотправляет старое. Downlevel v1 не открывает v2 молча. После reboot/паузы права не расширяются.
7. 0/1/несколько ценовых точек, free/unavailable, KZT/EUR/USD/JPY, истёкший NBK и «≈ RUB» проверить глазами. Фактические Steam API не включать без отдельного разрешения владельца.
8. Сохранить SHA, версию комплекта, конфигурацию Windows/DPI, наблюдаемые результаты, логи без секретов и явное решение владельца. До этого Ready for review/merge не выполнять.

## Публикация и CI

Первая GitHub-попытка [49653602320](https://github.com/Troyevv/Marvin/actions/runs/49653602320) на merge `56a0958288c7242bd4c923e1e7ae5cdfc6d7f471`, head `5c2cc02`: scope отказал из-за отсутствующего release note (номер PR ещё не был известен при первом push); PR gate закономерно отказал вслед за scope, продуктовые jobs были skipped. [Лог](github-first-ci.txt). После открытия #256 добавлен корректный fragment с `pr:256`, проверен production-валидатором; это исправление метаданных, не обход gate. Следующая полная попытка ещё не засчитана; ни сборка, ни общий gate не объявляются зелёными заранее.

Доказательства: [baseline failures](baseline-proof.txt), [81 passed](final-proof.txt), [9 routing tests](ci-routing.txt), [локальный полный CI-harness с environment error](ci-harness-attempt.txt), [MARVIN offscreen](ui-marvin.txt), [COVAS offscreen](ui-covas.txt), [первая нативная ошибка](native-first-failure.txt), [повтор нативной ошибки](native-repeat-failure.txt), [нативный baseline](native-baseline.txt), [native MARVIN pass](native-marvin-pass.txt), [native COVAS pass](native-covas-pass.txt).

Просмотренные примеры: [MARVIN Library](frames/marvin-ReferenceLibrary.png), [COVAS Library](frames/covas-ReferenceLibrary.png), [MARVIN Wishlist](frames/marvin-Wishlist.png), [COVAS Wishlist](frames/covas-Wishlist.png), [нативный Windows Wishlist](frames/native-marvin-Wishlist.png). Полные кадры сохранены в изолированных artifacts; эти изображения не являются установленной пользовательской приёмкой.

## Воспроизведение локальных проверок

Из доверенного каталога, Python проекта с `-I`:

```text
python -I tests/steam_isolated.py <repo> unittest test_steam_stabilization test_steam test_r18_integration test_runtime test_modular_core test_ipc_wait.ListenerTests.test_close_between_stop_check_and_exec
python -I tests/steam_isolated.py <repo> tests/steam_benchmark.py <output.json> <label>
python -I tests/steam_isolated.py <repo> tests/steam_capture.py <frames> marvin
python -I tests/steam_isolated.py <repo> tests/steam_capture.py <frames> covas
```

Runner перенаправляет профиль/temp в artifacts, запрещает внешний Python socket/DNS и разрешает loopback для IPC. Это не OS sandbox: native extensions/subprocess не считаются автоматически изолированными. Запускаются только проверенные синтетические fixtures; Windows user-data/native network isolation требует отдельной VM/firewall. Не запускать весь discover с пользовательским профилем под видом изоляции.
