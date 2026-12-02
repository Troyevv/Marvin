# Rich Response v1

`marvin_show_message` по-прежнему принимает `message_id`, `source`, `title`, `content_markdown`, необязательные `persistent` и `related_task_id`. Готовый ответ можно отправить одним вызовом. Если присутствует `rich_response`, центр управления и локальная история показывают его блоки в переданном порядке. Markdown можно приложить как запасное представление. Старые сообщения читаются без переписывания. Миграция core v4 → v5 добавляет журнал ревизий с резервной копией перед обновлением.

[Аргументы для работающего примера tools/call](rich-example.json) · [JSON Schema v1](rich-response-v1.schema.json)

```json
{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"marvin_show_message","arguments":{"message_id":"report-04","source":"Codex","title":"Проверка","rich_response":{"version":1,"blocks":[{"type":"metrics","items":[{"label":"Измерения","value":24,"unit":"шт."}]},{"type":"markdown","text":"Проверка **завершена**."}]}}}}
```

| Тип | Данные |
| --- | --- |
| markdown, heading | Текст CommonMark или заголовок уровня 1–3 |
| metrics, comparison | Набор значений с единицей либо пара до/после |
| chart | line, bar, horizontal или donut. У каждой серии столько же значений, сколько меток. null обозначает пропуск. Кольцо принимает одну неотрицательную серию |
| table | Заголовки и строки одинаковой ширины. Числа, строки и null |
| progress, status | Процент 0–100 или сообщение уровня info/success/warning/error |
| steps | Шаги с состоянием pending/running/success/error/skipped и пояснением |
| code, divider | Инертный текст кода с языком либо разделитель |

Размер нормализованного Rich Response ограничен 16 КиБ UTF-8 и 32 блоками. У графика до 6 серий и 160 категорий, у кольца до 12 категорий. В таблице до 12 столбцов и 64 строк. Версия, типы, поля и конечность чисел проверяются до записи. Код и HTML в исходном тексте инертны. Изображения Markdown отбрасываются. Ссылки HTTP(S) в Markdown открываются только при действии пользователя. Блоки операций служат для отображения, запись и одобрение выполняются прежними инструментами с локальным согласием.

## Последовательные обновления

Для каждого вызова `marvin_update_message` нужны уникальный для сообщения `message_id`, целая `revision` и объект `update`. Следующие строки — отдельные объекты arguments для одного инструмента.

```jsonl
{"message_id":"job-42-summary","revision":1,"update":{"op":"create","title":"Проверка","source":"Codex","response":{"version":1,"blocks":[]}}}
{"message_id":"job-42-summary","revision":2,"update":{"op":"append","blocks":[{"type":"progress","label":"Обработано","value":50}]}}
{"message_id":"job-42-summary","revision":3,"update":{"op":"replace","index":0,"block":{"type":"progress","label":"Обработано","value":100}}}
{"message_id":"job-42-summary","revision":4,"update":{"op":"finish"}}
```

Ревизии строго последовательны от 1 до 256. Последняя допустимая ревизия закрывает сообщение. Повтор с тем же содержимым возвращает актуальную квитанцию. Изменённый повтор или пропуск даёт conflict. После разрыва вызовите `marvin_get_stream_status` с тем же ID, прочитайте `data.revision` и `stream_state`. Незавершённый ответ можно продолжить в течение 120 секунд после последней принятой ревизии. Вместо finish производитель может передать error или cancel с полем detail. После timeout либо другого терминального состояния для продолжения нужен новый ID. Состояние доставки queued/displayed/dismissed/expired независимо от состояния производителя. Для каждого обновления действует то же разрешение message.

## Возможности транспорта

Secure MCP Tunnel пересылает MCP-запросы к локальному серверу. Streamable HTTP поддерживает доставку сообщений JSON-RPC через HTTP и SSE. В стандартном tools/call Marvin получает сформированные аргументы. Контракт не предоставляет серверу подписку на внутренние токены ответа в беседе ChatGPT. В этой реализации содержимое постепенно меняется только при получении явных обновлений от отправителя. Последовательность подходит клиентам с собственным источником событий, в том числе будущей интеграции Codex. Сам R1.5 здесь не реализован.

[Спецификация транспорта MCP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [Контракт инструментов MCP](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) · [Официальный tunnel-client](https://github.com/openai/tunnel-client)
