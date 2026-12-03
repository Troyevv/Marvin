# Протокол аудита и приёмка

3 декабря 2026 года, Debian GNU/Linux 13 x86-64, Python 3.12.14, mcp 1.30.0. Использовано общее изолированное окружение из Linux-зависимостей lock #42, исходники каждого запуска взяты из собственного worktree через PYTHONPATH. Наборы выбраны по рискам MCP. Платные turns, внешний webhook на реальный адрес, пользовательские журналы, настоящий рабочий стол, реестр Windows и UAC в этих проверках не использовались.

## Повтор автоматической проверки

Команды ниже выполняются из корня соответствующего worktree после подготовки Python-окружения по lock. Для тестов задать `PYTHONPATH=src:tests`, `QT_QPA_PLATFORM=offscreen` и `QT_QUICK_BACKEND=software`. Каждую группу после первой колонки передать команде `python -m unittest -v`. Префикс класса в строках с несколькими методами относится к каждому методу.

| Ревизия | Выбор тестов | Результат этого аудита |
|---|---|---|
| main | test_operations.OperationTest, test_rich_response.RichResponseTest | 13 прошли, два пропуска — native_registry_and_helper и uac_cancel_does_not_apply, оба требуют disposable Windows |
| main | test_probe.RuntimeJobWireTest, test_probe.WireTest.test_tools_and_reconnect, test_probe.WireTest.test_lost_write_response | 4 прошли. Клиент и сервер по HTTP, фальшивый backend маркеров, переподключение, конкурентный повтор и локальный Qt |
| #39 | test_edgpt.Fixture | 15 прошли. Синтетические журналы, занятая/полная БД, sidecar, граница commit, повторный импорт, backup и восстановление |
| #40 | test_codex.AdapterTests с методами test_text_continue_stream_and_replay, test_crash_revocation_restart_timeout_and_no_retry, test_sandbox_refusal_preserves_discovery_and_blocks_turn, test_ineffective_child_overrides_preserve_discovery_and_block_dispatch, test_png_identity_recipient_and_ephemeral_session | 5 прошли. Дочерний процесс — локальный stdio fixture |
| #41 | test_dot.DotTests с методами test_two_cursors_restart_retention_and_unknown_observation, test_typed_catalog_publish_retries_and_notification_policy, test_protocol_to_local_answer_cancel_and_revocation, test_callback_signature_covers_exact_body_and_refuses_redirect, test_migration_backup_restore_revokes_categories, test_async_answer_history_timing_and_durable_delivery, test_failed_delivery_has_one_local_notice_without_false_receipts, test_v3_answers_migrate_to_history_without_invented_times_or_popups | 8 прошли. Локальная SQLite, синтетические получатели, проверка подписи и корреляции |
| #41 | test_policy_versions.GrantCompatibility | 6 прошли. Совместимость v1/sidecar, сохранение неактивных прав и повторное локальное решение |
| #42 | test_desktop_capture.Binding, test_desktop_capture.CapturePolicy | 11 прошли. Селекторы, тестовые инвентари и pixels, отказ, expiry, устаревшая цель, смена получателя, отзыв и параллелизм |

На итоговых пяти HEAD всего 64 теста, из них 62 прошли и 2 пропущены. На первоначальном HEAD #41 отдельно прошли 11 тестов (пять Dot и шесть политики), повторные прогоны исключены из итогового количества. В дополнение получены реальные JSON-RPC ответы пяти серверов через HTTPX ASGITransport. Это внутрипроцессная проверка сериализации и discovery без туннеля. Независимый набор test_probe проверяет также соединение по сокету. Полный CI проектных веток в работе над документацией не повторялся.

### Получение схем

Для каждой ревизии запустить следующий фрагмент из её корня в отдельном Python-процессе с `PYTHONPATH=src`. Параметр `ref` заменить одним из `main, 39, 40, 41, 42`. Все серверные инструменты регистрируются штатным create_server. Подстановки нужны только для доступности интерфейсов при перечислении.

```python
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from marvin.mcp.access import LocalAccess
from marvin.mcp.probe import Probe, create_server

ref = "main"

async def catalogue():
    access = LocalAccess()
    probe = Probe(None, SimpleNamespace(process=SimpleNamespace(is_alive=lambda: True)), access)
    registry = Mock(modules={"codex": object()} if ref == "40" else {})
    if ref == "40":
        access.module("codex", True)
    if ref == "42":
        probe.desktop = object()
    options = {"dot": Mock(), "requests": object()} if ref == "41" else {}
    server = create_server(probe, jobs=object(), operations=object(), registry=registry, **options)
    app = server.streamable_http_app()
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765",
        headers={"Accept": "application/json, text/event-stream"},
    ) as client:
        async def rpc(method, params):
            response = await client.post("/mcp", json={
                "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
            })
            response.raise_for_status()
            return response.json()["result"]

        await rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                 "clientInfo": {"name": "audit", "version": "1"}})
        return {tool["name"]: tool for tool in (await rpc("tools/list", {}))["tools"]}

tools = asyncio.run(catalogue())
print(len(tools), sorted(tools))
```

Четыре файла в schemas содержат сами объекты Tool. Для #39 применим main.json без изменений. Для #40–42 загрузить main.json и заменить/добавить записи из **одного** соответствующего файла PR. Поля inputSchema, outputSchema, annotations и description сохранены такими, какими их получил клиент. Два формата PNG корректно обходятся без обязательной outputSchema. Следующий срез надо снимать повторным tools/list на каждом HEAD.

| HTTP-каталог | Tool-объектов | Сумма байтов компактных объектов Tool | Проверено ссылок $ref | После выключения |
|---|---:|---:|---:|---|
| main | 19 | 59 078 | 100 | EDGPT убирает одно имя |
| #39 | 19 | 59 078 | 100 | EDGPT убирает одно имя |
| #40 | 25 | 69 321 | 106 | Codex убирает шесть |
| #41 | 28 | 85 014 | 137 | Dot убирает девять, оба общих инструмента сообщений остаются |
| #42 | 24 | 72 613 | 118 | Desktop убирает пять новых и probe_get_image |

Метрика — UTF-8 от `json.dumps(tool, ensure_ascii=False, separators=(",", ":"))`, без массива, HTTP/JSON-RPC-обёртки и instructions. Она измеряет объём описаний до обработки клиентом. Число LLM-токенов зависит от сериализации и токенизатора клиента. На main крупнейшие определения — marvin_update_message (11 571 байт) и marvin_show_message (8 666). Результаты с полными планами или текстом в двух MCP-полях могут дополнительно расходовать контекст. При оптимизации сравнивать способность клиента построить вызов, включая распознавание вложенных блоков.

Каждая input/output schema проверена Draft202012Validator.check_schema, каждая локальная ссылка разыменована в пределах собственного schema root. Четыре зафиксированные схемы входа сообщений на main и #41 совпали с HTTP, у девяти Dot совпали схемы входа и выхода. На первоначальном HEAD #41 каталог занимал 78 747 байт. Новый HEAD расширил dot_answer_request, добавил delivery=stored в четыре общие квитанции и миграцию Dot v3→v4 с восстановлением записей истории. Имена инструментов сохранились. Это проверка опубликованной структуры. Приёмка реального конструктора вызовов LLM остаётся отдельной. [правило проекта](https://github.com/Troyevv/Marvin/blob/daa0118fdca5deb4913ea507fd76334ab611e2ef/AGENTS.md#L61) · [эталон сообщений](https://github.com/Troyevv/Marvin/blob/daa0118fdca5deb4913ea507fd76334ab611e2ef/docs/integration/message-tools.schema.json#L1) · [эталон Dot](https://github.com/Troyevv/Marvin/blob/b0af025cd7453655523784a32dbb9f1d28030416/docs/integration/dot-tools.schema.json#L1)

## Воспроизводимые наблюдения

У каждого сценария указано, какие данные достаточно сравнить. Проверки прав и границ доверия ограничены чтением схем, существующими защитными тестами и анализом исходников. Все профили и идентификаторы тестовые.

| ID | Стенд и действие | Фактический результат | Критерий исправления |
|---|---|---|---|
| D01 | На main в новом TemporaryDirectory сохранить access-policy.json с `{"version":1,"allowed":["codex"]}`. Создать LocalAccess(Path(directory)). Запускать runtime не требуется | ValidationError, тип literal_error. Уже воспроизведено на Linux. Задача #45 описывает аналогичный Windows-сбой | Ядро доступно локально, неизвестное право сохранено неактивным. После появления владельца право требует локального пересмотра |
| D02 | Прочитать константы application_id и список первых миграций для codex в #40 и dot в #41. Сравнение статическое, пользовательская БД не нужна | Один ID 0x4D5604, разные таблицы первого поколения. Обычные имена файлов различны | Уникальные владельцы и ID. Проверка на синтетической резервной копии другого модуля завершается отказом до пользовательской записи |
| D03 | В HTTP-снимках выбрать outputSchema.properties.data для marvin_verify_storage, marvin_get_task, marvin_cancel_task и codex_* | У всех девяти `type=object, additionalProperties=true`, перечисление обязательных полей отсутствует | Клиент по схеме определяет поля квитанции, результата, null и pending/terminal |
| D04 | В create_server передать тестовый Registry с EDGPT, у которого available и revision равны None, а last_observation явно задано. Разрешить edgpt_read, вызвать edgpt_get_source_health | В data оба поля null, в meta completeness=complete, observed_at=null. Анализ #39 показывает ту же потерю при известном last_observation | Доступны известное время наблюдения, отдельное время источника, unknown/partial и причина |
| D05 | Временные core и system из test_operations.OperationTest, backend Markers в памяти. Вызвать case.plan(), подменить часы на plan.expires+1, прочитать page(0,10), get(id), page(0,10). Не одобрять план | Получены awaiting_approval → expired → expired. Никакой системный шаг не запускался | Список и карточка с одним состоянием часов согласованы до фонового опроса панели |
| D06 | В #40 и #41 дать только read, прочитать marvin_get_capabilities при включённом модуле. Сравнить с guards обработчиков. Снова снять tools/list после выключения Dot | Для codex_analyze_probe объявлено только codex. Для вариантов уведомления и статуса указано message. Необходимые дополнительные условия видны только в реализации | В discovery различимы scope, условный аргумент, готовность получателя и сверка в момент вызова |
| D07 | На main проверить JSON Schema и вызвать обработчик с теми же данными в тестовом профиле. Для show_message задать только message_id, title и source. Для list_tasks передать `{"limit":"2"}`, использовать пустую страницу тестового Jobs | Первый вход проходит JSON Schema и получает invalid_argument, при втором JSON Schema отклоняет запрос, а Gateway возвращает успешную страницу | Схема, сервер и примеры одинаково трактуют оба случая |
| D08 | Статически проследить ветвь исключения при EnumWindows в #42 до формирования Result. Для независимой приёмки использовать переменный набор одноразовых тестовых окон | Обработчик перечисления пропускает запись, не возвращая счётчик. В ответе единственное разрешённое значение полноты — complete. Частоту явления на Windows здесь не измеряли | При неполном перечне доступны ограничение/причина, не раскрывающие заголовка окна |
| D09 | В HTTP-стенде установить Mock транспорта в probe.window.tunnel, дать read, вызвать marvin_get_capabilities, сравнить request_received.call_args.args[1] и structuredContent.request_id | ID различались на main, #40 и #41 | Квитанция успешного и ошибочного запроса коррелируется с обслужившим её журналом |

**Протоколы.** В тесте совместимости к POST server/discover были добавлены заголовки `MCP-Protocol-Version: 2026-07-28` и `Mcp-Method: server/discover`, поля protocolVersion, clientInfo и clientCapabilities в пространстве io.modelcontextprotocol внутри params._meta. HTTP 400, JSON-RPC -32600, поддерживаемые версии в сообщении — 2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25. initialize на последней версии вернул listChanged=false. Это ограничение версии и основа для продуктового решения о поддержке нового протокола поверх HTTP. [правила метаданных](https://modelcontextprotocol.io/specification/2026-07-28/basic) · [актуальная спецификация инструментов](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) · [реализованная версия](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## Ранее полученная ручная и платформенная приёмка

| Канал | Подтверждение | Граница свидетельства |
|---|---|---|
| Основной MCP и probe | Владелец проверил отдельный туннель, чтение, запись, повтор ключа, видимый текст, отказ без выдачи права | В обычном ChatGPT модель не прочла код в обоих форматах. В отдельной сессии Codex модель вернула шесть знаков, у владельца не было независимой сверки кода. [R1.1](https://github.com/Troyevv/Marvin/blob/daa0118fdca5deb4913ea507fd76334ab611e2ef/docs/integration/R1.1-results.md#L11) |
| System | До R1.4 владелец подтвердил автоматический диалог, отказ, несколько шагов, изменения user/machine с повышением и rollback | Отказ UAC на его ПК не проверен. Отдельной ручной отметки на каждый get/list/cancel на текущем SHA нет. [R1.3](https://github.com/Troyevv/Marvin/blob/daa0118fdca5deb4913ea507fd76334ab611e2ef/docs/integration/R1.3.md#L55) |
| Codex | По описанию #40 владелец на Windows подтвердил вход по подписке, модели и квоты на более ранней ревизии | Полный turn, продолжение сессии, зрение и доставка в обычный ChatGPT на HEAD открыты. [PR #40](https://github.com/Troyevv/Marvin/pull/40) |
| Dot и Events | Владелец получил контекст и опубликовал первый брифинг на Windows. Dot показал событие при настройке задачи | Сервис задач дважды сообщил об ошибке и не сохранил задачу. Трассы тех попыток нет. Причина неизвестна. В другой сессии владелец сообщал о фоновом вызове и сообщении, без сквозного измерения от локального события. Реальный challenge, получение коррелированного ответа и работа в фоне на HEAD не подтверждены. [R1.6 Events](https://github.com/Troyevv/Marvin/blob/b0af025cd7453655523784a32dbb9f1d28030416/docs/integration/R1.6-events.md#L34) |
| Desktop | В Windows CI семь снимков через HTTP, свежий визуальный маркер проверен по пикселям, отказ и отзыв проверены тестовым UI. На итоговом повторе медиана от согласия 1375 мс, полный запрос 1532 мс, peak worker до 132,6 МиБ | Один runner, его разрешение и драйвер. Отдельно нужны клиент ChatGPT, физические DPI/мониторы, защищённые окна и игра. [прогон #42](https://github.com/Troyevv/Marvin/actions/runs/47050116372) · [условия #42](https://github.com/Troyevv/Marvin/pull/42) |
| EDGPT | #39 сообщает о проверках SQLite/replay, Windows CI и визуальной проверке экранов на синтетических журналах | Скорость, охват архива и работа рядом с установленным EDGPT на ПК владельца требуют ручной сверки. [протокол #39](https://github.com/Troyevv/Marvin/pull/39) · [сценарий](https://github.com/Troyevv/Marvin/blob/857ffe121600687d6189903cc42bb28ab86a4c6a/docs/integration/R2.1.md#L7) |

<a id="manual"></a>
## Дополнительная ручная приёмка

| Проверка и среда | Действие | Наблюдаемый критерий и сохраняемое свидетельство |
|---|---|---|
| Профиль и IPC, отдельная Windows VM | Переходы main ↔ каждый PR и общий R1.8 на копиях: новая, старая, с неизвестным grant, повреждённая, неподдерживаемая, восстановленная; пара несовместимых reader/writer | Локальная диагностика доступна, права закрыты при неопределённости, старые approvals не оживают. До и после сверить версии, список неактивных имён, контрольные суммы оригиналов и историю |
| Интеграция #45 | Зарегистрировать тестовый доверенный модуль, затем отключить, удалить и имитировать ошибку старта. Повторить с дубликатом tool/grant/store ID и сменой владельца | Изменять ядро не требуется. У клиента и UI одна версия реестра. Старые права остаются неактивными. Отключённые инструменты исчезают после refresh, фоновые задачи и ресурсы модуля завершаются. System/Desktop продолжают работу |
| MCP-клиенты | Для старого туннельного клиента и поддержанного нового выполнить initialize, tools/list и выборочные чтения, проверить кэш до и после disable/enable. На объявленной новой версии отдельно проверить discover | Зафиксировать согласованную версию, число инструментов и реальный код ошибки. Разрешения остаются закрыты после повторного включения |
| Rich Response, обычный ChatGPT и оба профиля UI | Без подсказки из репозитория построить пример каждого типа блока (Markdown, heading, metrics, table, chart, progress, status, steps, comparison, code, divider) и четырёх chart.kind. Испытать create, append, replace, finish/error/cancel, обрыв и восстановление по квитанции | Клиент видит вложенные типы, составил валидный запрос. Последняя ревизия согласована с реальной отрисовкой. Снимок синтетического UI и обезличенная квитанция, включая ограничения доступности |
| Системная операция в одноразовой VM, по отдельному согласованию | Для согласованной тестовой цели проверить просмотр плана, отказ, истечение, отмену между шагами, UAC-отказ, потерю ответа, restart и отдельную компенсацию. До разрешения использовать in-memory backend | Проверить terminal/partial/needs_review на каждом шаге, согласованность списка и карточки, отсутствие повторного внешнего эффекта. Приложить только время и синтетический operation_id |
| Desktop, два монитора и проверочные окна | Отрицательные координаты, 100/150% DPI, hot-plug, foreground и перекрытое окно, закрытие окна, отзыв во время согласия, после захвата и перед передачей, параллельные запросы, блокировка сессии | Получатель и пиксельная цель совпадают с показанным в диалоге. Для отказа и просрочки нет image block. Сохранить размеры, время и факт сверки кода, без реальных кадров |
| A02 и внешние провайдеры, только с согласием владельца на передачу и расход квоты | По одному новому коду для обычного ChatGPT, Dot в фоне и Codex. Проверить выбранный маршрут и отдельное согласие на внешнего получателя, отключить provider в ожидании | Сверить строку модели с локальным кодом. Различать prepared, delivered и visually verified. При недоступности нет автоматической пересылки другому провайдеру |
| Codex с открытым штатным приложением | Сначала выбрать доступную модель и проверить isolation и effective settings. При отдельном разрешении выполнить минимальный text turn, reconnect, continue, interrupt и смену аккаунта на тестовом профиле | Обычный Codex сохраняет собственные настройки, доступные команды и hooks из анализа исключены. У пользователя корректный partial/terminal, квота и точный получатель, ключ повтора восстанавливает задачу |
| Dot Events на тестовом аккаунте | Зарегистрировать и продлить lease, затем прервать получение и восстановить tunnel. Повторить возврат идентичного ответа, отказ, отмену, expiry и unsubscribe через тестовый peer. При отдельном разрешении проверить реальную задачу Dot в фоне | Записать этапы advertisement/list/subscribe/challenge/accepted/answered без адресов, токенов, подписей и содержимого запроса. Сверить popup и history-only, DND, фокус приложения, delivered_at/started_at/answered_at при изменении порядка квитанций и обе истории после рестарта. Отдельно измерить время до ответа и подтвердить владельца подписки |
| EDGPT с копией журнала и двумя игровыми контекстами | Проверить неполную последнюю строку, повтор импорта, restart, WAL backup/restore, смену источника. Сверить каждую завершённую запись по порядку; после отключения MCP collector продолжает работу | Сохраняются bytes, offset, поколение, идентичность и cursor каждого потребителя. Для старого/недоступного Status.json MCP сообщает исходное время и причину неизвестности |
| Нагрузка и утечки | На тестовых метках получить страницы с limit=1, последнюю страницу и изменённые фильтры, параллельно с медленным диском и отключением UI. Проверить таймауты, ротацию логов, backup, пиксельные ответы на пределе | Зафиксировать пропуски/дубли, p50/p95, RSS, размер ответов UTF-8, паузы Qt и asyncio, очистку workers после отмены. Служебные логи и диагностика не содержат тестовых секретов. Предметное хранилище учитывается отдельно |

По итогам интеграции повторить каталог с общим runtime на новом SHA и приложить сравнение с пятью снимками этого аудита. Владелец #45 может использовать матрицу без переноса коммитов из рабочих веток.
