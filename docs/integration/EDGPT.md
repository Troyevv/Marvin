# Аудит EDGPT для R1.1

Владелец указал репозиторий PanosFilGit/EDGPT. Аудит выполнен на ветке `main`, commit `7def7061d87a05e054a4d9f791f197c7b8908692`. Это версия исходников для переноса. Версию установленной на ПК сборки нужно сверить отдельно. [Дерево исходников](https://github.com/PanosFilGit/EDGPT/tree/7def7061d87a05e054a4d9f791f197c7b8908692)

## Как устроено подключение

- Штатный запуск на Windows — установить `EDGPT-Setup-0.2.0-beta.exe` и открыть EDGPT. Для запуска одного исходного MCP-сервера в окружении с Python установить `python -m pip install -r requirements.txt` и выполнить `python bin/mcp_server.py`. Каталоги данных задают `ELITE_JOURNAL_DIR` и `EDGPT_DATA_DIR`. По умолчанию используются сохранения Elite и локальный каталог `data`. Для воспроизведения аудита ниже используются только временные каталоги. [Quick Start](https://github.com/PanosFilGit/EDGPT/blob/7def7061d87a05e054a4d9f791f197c7b8908692/QUICKSTART.md)
- В upstream задан Python SDK `mcp[cli]<2` без точной версии. Сервер регистрирует Python-функции через `@mcp.tool()`; FastMCP обслуживает stateless Streamable HTTP на `127.0.0.1:8000/mcp` с JSON-ответами. Конкретная версия протокола согласуется при MCP initialize. HTTP-сервер состояния на 8080 и необязательный GitHub Relay представляют другие пути чтения. [MCP-сервер](https://github.com/PanosFilGit/EDGPT/blob/7def7061d87a05e054a4d9f791f197c7b8908692/bin/mcp_server.py)
- Для удалённого ChatGPT launcher умеет настроить профиль официального `tunnel-client.exe` командами `init --profile … --tunnel-id … --mcp-server-url …` и `run --profile …`. Клиент устанавливает исходящее соединение. Launcher передаёт ключ управления туннелем через `CONTROL_PLANE_API_KEY`, сохранённые секреты защищает Windows DPAPI. Сам локальный MCP-сервер из этого commit не проверяет пользовательский bearer или scopes. Конфигурация конкретного рабочего ПК в репозитории отсутствует. [Launcher](https://github.com/PanosFilGit/EDGPT/blob/7def7061d87a05e054a4d9f791f197c7b8908692/launcher.py)

## Контракты исходного сервера

Этот commit объявляет 11 инструментов. Ниже четыре контракта из A01. В выгрузке FastMCP 1.30.0 у всех четырёх отсутствует `outputSchema`. Имена и значения полей предметного ответа проверены по обработчикам и запуском исходного кода с синтетическим журналом. [Выгрузка входных и выходных схем](edgpt-tools.json) · [Доступ к истории](https://github.com/PanosFilGit/EDGPT/blob/7def7061d87a05e054a4d9f791f197c7b8908692/bin/history_store.py)

| Инструмент | Вход | Возвращаемое значение Python и поведение |
|---|---|---|
| `get_elite_state` | `{}` | Объект с `location_event` (приоритет Location, FSDJump, CarrierJump), `loadout`, `status`, `navroute`, `history_summary`, `recent_events` (до 250) и `live_json_files`. Снимки и события могут быть null. Сводка включает путь к БД, числа файлов/событий, первую/последнюю дату и счётчики по типам событий, системам и кораблям. |
| `get_status` | `{}` | Содержимое Status.json; при отсутствии файла, ошибке чтения/разбора или пустом значении — `{}`. |
| `get_navroute` | `{}` | Содержимое NavRoute.json с тем же fallback. Обработчик сохраняет поля источника. |
| `get_recent_events` | Необязательный целый `count`, по умолчанию 250 | Список сырых событий с оригинальными полями. Обработчик ограничивает count диапазоном 1–5000. Последние N по ID возвращаются в порядке вставки от старых к новым. Границы реализованы в коде и не объявлены в JSON Schema. |

У этого upstream словарь поступает в текстовом блоке с JSON, список — в отдельных блоках по элементам. На пустой истории блоки списка могут отсутствовать. Необходимость читать настоящие журналы для проверки контракта отсутствует.

## Что перенесено

В `src/marvin/mcp/probe.py` адаптированы создание FastMCP с `stateless_http=True, json_response=True`, регистрация через `@mcp.tool()` и запуск серверной реализации Streamable HTTP SDK (асинхронная точка входа для общего жизненного цикла HTTP-клиента). В процедуре перенесена настройка HTTP-профиля туннеля из launcher. Сохранено уведомление об авторских правах. [Лицензия исходника](EDGPT-LICENSE.txt)

Marvin использует отдельные имя сервера, loopback-порт, профиль, tunnel ID и каталог fixture. Для доступа к действиям добавлены OAuth resource server и локальные разрешения. Старые игровые запросы продолжают обслуживаться EDGPT. Перенос игровых обработчиков, SQLite игры и launcher относится к другим задачам.

## Воспроизведение

После `uv sync --locked` в Marvin выполнить из его корня. Скрипт проверяет SHA и чистоту checkout, затем запускает оригинальные обработчики с временными Status.json, NavRoute.json и Journal.01.log.

```sh
git clone https://github.com/PanosFilGit/EDGPT.git ../EDGPT-audit
git -C ../EDGPT-audit checkout 7def7061d87a05e054a4d9f791f197c7b8908692
uv run --locked python tests/audit_edgpt.py ../EDGPT-audit
```
