# P2-D · стенд n8n для проверки чтения

[Задача #129](https://github.com/Troyevv/Marvin/issues/129) · [Контракты P2](P2.md) · [ТЗ §4](SPEC.md) · [Результаты P0](P0.md) · [Риски публикации](P0-publication.md)

Только чистый изолированный Linux-хост с одним доверенным оператором и синтетическими данными. Не подключать общую сеть Docker, прокси, туннели, рабочие credentials или Marvin Server. Ограничить доступ к самому хосту и исходящий трафик. На многопользовательском хосте одного loopback недостаточно. На стенде нет регистрации в Marvin, выдачи разрешений, владельческого подтверждения и запуска из MCP. Реальный допуск закрыт до P2-F и выполнения условий P0.

## Запуск

[Compose](../../../packaging/server/n8n/compose.yaml) использует один образ Community 3.5.6 с SQLite и встроенными узлами. Внешние пакеты и отдельный сервер БД не нужны. Проверяемый профиль P0 — Linux x86_64, rootless Docker Engine 29.9.2, Compose v2.40.3. Образ закреплён за платформенным манифестом linux/amd64. Сверять также image ID с config digest из P0. Смена тега, digest, платформы, узлов или значимых настроек требует повторных проб P0.

В Bash из корня checkout проверить версии, локальный Docker context, отсутствие слушателя на 5678 и одноимённых проектов и томов. Команды ниже рассчитаны на новый стенд. Сохранить имя проекта и абсолютный путь ключа для повторных запусков.

```bash
set -euo pipefail
umask 077
docker context show
docker version
docker compose version
ss -lnt 'sport = :5678'
docker compose ls -a
docker volume ls
cd packaging/server/n8n
lab=$(mktemp -d /var/tmp/marvin-n8n.XXXXXXXX)
export N8N_KEY_FILE="$lab/encryption_key"
openssl rand -hex 32 | tr -d '\n' > "$N8N_KEY_FILE"
chmod 0444 "$N8N_KEY_FILE"
dc() { docker compose -f compose.yaml -p marvin-p2d "$@"; }
dc config --quiet
dc pull
test "$(docker image inspect --format '{{.Id}}' "$(dc config --images)")" = \
  sha256:2a3d82aa9f8d94695ce6cfa51bc331b56e2ebe7d916fb12463bfefe205eaf440
dc up -d --pull never --wait --wait-timeout 150
dc exec -T n8n n8n --version
dc port n8n 5678
curl --noproxy '*' -fsS http://127.0.0.1:5678/healthz/readiness
```

Ожидаются 3.5.6, только `127.0.0.1:5678` и HTTP 200. Проверка readiness не исполняет workflow. Открыть `http://localhost:5678` в отдельном локальном профиле браузера, создать единственного тестового владельца. Не отключать Secure cookie. Не публиковать порт через другой интерфейс.

Файл доступен для чтения контейнерному UID при rootless mapping. На хосте **обязателен закрытый каталог 0700** без ACL для посторонних. В контейнер передаётся только файл через Compose secret. Путь указывает на постоянный файл вне checkout. Для длительного хранения перенести каталог из временной области на защищённый диск до первого запуска. Не генерировать ключ повторно для существующего тома. Том `data` содержит `/home/node/.n8n`, включая SQLite, настройки и возможную копию ключа. Защищать весь том как секрет.

## Реквизиты и публикация

| Назначение | Настройка на стенде |
| --- | --- |
| Проверка публикации | Отдельный n8n API key только с `workflow:read`. Заголовок `X-N8N-API-KEY` только для GET известного разрешённого ID с `excludePinnedData=true`. |
| Выбор кандидатов | Другой ключ только с `workflow:list` для страниц активных workflow. Контролировать область данных независимо от `projectId`. В P0 фильтр можно было опустить. |
| Исполнение | На каждый пример отдельный Header Auth. Name точно `X-Marvin-Workflow-Key`, Value — независимо сгенерированное случайное значение (32 байта в hex). Сохранять в n8n Credentials и отдельно у тестового клиента по alias. |
| Регистрация в будущем | Раздельные ограниченные права чтения статуса и подачи предложения n8n → Marvin. Сейчас не выдаются. Решение владельца, его секрет, сессия, CLI и Linux-права недоступны workflow. |

API-ключи создать в Settings → n8n API с минимальным сроком. Не выдавать адаптеру publish, run или доступ к credentials. Ключи не помещать в Compose, URL, историю команд, шаблоны, pin data или логи. Не включать debug и не экспортировать рабочий граф. Модуль `mcp-registry` отключён, иначе n8n при запуске сам запрашивает внешний каталог. Это не заменяет сетевую изоляцию.

**Следы в SQLite.** Сохранение истории успешных, ошибочных и ручных выполнений и промежуточного прогресса отключено. В 3.5.6 даже при `none` после завершения в холодной копии обнаружены записи с `deletedAt` и синтетическими входами в `execution_data`. Это логическое удаление. Данные могут оставаться в БД, WAL и копиях. Значения проверенных ключей в записях исполнений и доступных логах не обнаружены. Не использовать конфиденциальные данные. Проверка хранения и очистки — [обязательное условие допуска реальных исполнений в P2-F](P2.md#обязательное-условие-допуска-реальных-исполнений-в-p2-f).

1. Создать два Header Auth в Credentials. В новом пустом workflow выбрать **Import from File** и один файл из таблицы. Повторить для второго в другом новом workflow. Импортируются только файлы из `workflows/`. В `manifests/` лежат отдельные контрактные примеры для тестов P2-A с вымышленными ID. Не копировать их в `workflows.json`.
2. В Webhook 2.3 сверить POST, уникальный путь и Header Auth. Выбрать свой credential. Сверить режим **Using Respond to Webhook Node**, единственную связь с Respond to Webhook 1.5, JSON и HTTP 200. Не добавлять другие узлы. Сохранить и явно нажать **Publish** один раз.
3. Сопоставить alias из манифеста с ID выбранного Header Auth. По GET `/api/v1/workflows/{id}?excludePinnedData=true` сверить `active`, ID workflow, `activeVersionId`, `activeVersion.workflowId`, `activeVersion.versionId`, опубликованный граф и settings. Для стендовой проверки подставить полученные ID вместо обоих `example_*` в памяти. Выполнить `check_publication` с точным списком разрешённых ID и соответствием alias → ID credential. Fingerprint вычисляет P2-A. Отсутствие достоверной привязки запрещает отправку.

| Импорт и контракт | Путь после `/webhook/` | Поля input → data |
| --- | --- | --- |
| [Эхо](../../../packaging/server/n8n/workflows/echo_report.json) · [схемы](../../../packaging/server/n8n/manifests/echo_report.json) | `marvin/echo_report/v1` | `{"label":"mvp"}` → `{"label":"mvp","count":1}`. От 1 до 80 символов. |
| [Предупреждения](../../../packaging/server/n8n/workflows/count_warnings.json) · [схемы](../../../packaging/server/n8n/manifests/count_warnings.json) | `marvin/count_warnings/v1` | `{"statuses":["ok","warning","ok"]}` → `{"warnings":1}`. От 1 до 32 значений `ok` или `warning`. |

## Синтетическая проба и диагностика

Выполнить [автотесты P2](P2.md#проверки) из корня с установленным wheel. Для проверки выражений вне n8n требуется Node.js, для проверки конфигурации — Compose. При отсутствии инструментов учитывать пропуски тестов. Отдельно проверить опубликованные шаблоны на этом стенде. Ручной запуск редактора и `/webhook-test/` не проверяют production Webhook.

Отправить по одному POST с новым `request_id` на каждый путь. Только loopback, JSON UTF-8, Header Auth нужного примера, без redirect, proxy и повторов. Пример для эха (UUID заменять при каждой независимой пробе):

```json
{"schema_version":1,"request_id":"93ed0249-30b4-4a3c-b351-ec7560a191a6","device_id":"071a450c-8bb3-47ba-b214-6cb0540e227a","workflow_id":"echo_report","revision":1,"input":{"label":"mvp"}}
```

Ожидается HTTP 200 с единственным объектом:

```json
{"schema_version":1,"request_id":"93ed0249-30b4-4a3c-b351-ec7560a191a6","status":"ok","data":{"label":"mvp","count":1}}
```

- P2-A отвергает неверный тип, пропуск, лишнее поле, выход за границы или неизвестный статус до сети. В отдельной прямой отрицательной пробе шаблон возвращает тот же ID и `status: error` с `error.code: invalid_domain_input`. P2-C проверяет закрытую обёртку и результат, повторно читает публикацию. Не возвращать заголовки и весь вход.
- На свежих тестовых запросах проверить отсутствие ключа, чужой Header Auth и API key вместо Header Auth. Ожидается отказ. В P2-C любой 401/403 после POST, 404, таймаут или ответ без подтверждённого результата для данного ID означает неизвестный исход. Закрыть повторные вызовы и смену редакции до достоверной сверки по `request_id`. Не делать автоматический retry или откат к старому пути.
- При недоступности проверить `dc ps`, порт и readiness, затем права ключа, ID, публикацию и путь через GET. При ошибке чтения API до POST отправок нет. При drift требуется новая редакция, совпадение последующих GET блокировку не снимает.
- Перед новой редакцией или откатом нужны подтверждённый disable, drain, сверка неизвестных исходов и снятие старой публикации. Сохранить slug, создать **новый объект n8n с новым ID**, увеличить revision, изменить путь и проверку revision в выражении, заново проверить привязки и получить отдельное решение владельца. Не редактировать действующие settings, граф и credentials. Не переиспользовать ID n8n или путь даже после удаления или restore. Два одинаковых GET и ожидание после публикации не доказывают, какой граф исполнится. При недостоверной истории или втором издателе допуск закрыт.

## Перезапуск и холодная копия

После остановки новых запросов и сверки незавершённых выполнить `dc restart n8n`, затем `dc up -d --pull never --wait --wait-timeout 150`. Проверить readiness и те же опубликованные ID и fingerprint через GET. Политика `unless-stopped` восстанавливает процесс при сбое, явную остановку отменяет оператор. Grace period Compose 60 с превышает 45 с штатной остановки n8n. Не использовать `down -v` для сохраняемого проекта.

Для копии остановить только n8n. Нужны GNU tar, GnuPG и sha256sum. Использовать защищённое место вне checkout, сильные пароли GPG вводить через pinentry, хранить отдельно от копии. Обе части зашифрованы, так как в томе могут быть и секреты. Сохранить проверенную версию Compose и контрольные суммы отдельно в доверенном месте.

```bash
backup=$(mktemp -d /var/tmp/marvin-copy.XXXXXXXX)
dc stop n8n
cid=$(dc ps -aq n8n)
test "$(docker inspect -f '{{.State.Status}}' "$cid")" = exited
docker cp -a "$cid:/home/node/.n8n/." - |
  gpg --symmetric --cipher-algo AES256 -o "$backup/data.tar.gpg"
gpg --symmetric --cipher-algo AES256 -o "$backup/key.gpg" "$N8N_KEY_FILE"
(cd "$backup" && sha256sum *.gpg > SHA256SUMS && sha256sum -c SHA256SUMS)
```

Обе суммы должны совпасть. При сбое не заменять прежнюю проверенную копию. Перенести архивы и суммы с временного диска в защищённое хранилище. Проверять восстановление отдельно, при остановленном исходном проекте и закрытом доступе к стенду. Выбрать ранее не использованное имя проекта и пустой том. Использовать только свою доверенную копию, Python 3 и закрытый зашифрованный диск для временной распаковки. Не запускать восстановленный n8n с рабочими credentials или доступом к внешним целям.

```bash
(cd "$backup" && sha256sum -c SHA256SUMS)
check=$(mktemp -d /var/tmp/marvin-check.XXXXXXXX)
(
  export N8N_KEY_FILE="$check/encryption_key"
  gpg -d "$backup/key.gpg" > "$N8N_KEY_FILE"
  chmod 0444 "$N8N_KEY_FILE"
  restore() { docker compose -f compose.yaml -p marvin-p2d-check "$@"; }
  mkdir -m 700 "$check/offline"
  gpg -d "$backup/data.tar.gpg" | tar -xf - -C "$check/offline"
  python3 - "$check/offline/database.sqlite" <<'PYTHON'
from pathlib import Path
import sqlite3
import sys
db = sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True)
if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
    raise SystemExit("integrity_check failed")
if (db.execute("PRAGMA application_id").fetchone() != (0,)
        or db.execute("SELECT count(*) FROM migrations").fetchone() != (386,)):
    raise SystemExit("unexpected database version")
PYTHON
  restore create --pull never n8n
  target=$(restore ps -aq n8n)
  test "$(docker inspect -f '{{.State.Status}}' "$target")" = created
  gpg -d "$backup/data.tar.gpg" | docker cp -a - "$target:/home/node/.n8n"
  restore up -d --pull never --wait --wait-timeout 150
  restore port n8n 5678
)
```

Для чистой БД стенда 3.5.6 ожидаются `application_id=0` и 386 миграций. Сверить с исходным стендом до запуска, при расхождении остановиться. Каталог `offline` содержит незашифрованные данные. Проверить чтение опубликованных версий и привязок. Только на изолированной копии синтетических примеров проверить расшифровку Header Auth новой тестовой пробой. Любое расхождение, потеря ключа или повреждение копии требует остановки. Не перезаписывать исходное состояние. Восстановленный снимок не доказывает актуальность истории. До независимой сверки ревизии и digest каталога в Core SQLite, использованных ID и путей и незавершённых запросов через Operations в P2-F регистрации остаются закрыты. Не переносить выданные права из резервной копии.

После сверки остановить проверочный проект командой `N8N_KEY_FILE="$check/encryption_key" docker compose -f compose.yaml -p marvin-p2d-check stop`. Удалить только временный стенд, его том и расшифрованные файлы после проверки принадлежности. Для исходного стенда использовать прежний ключ, проект и `dc up -d --pull never --wait --wait-timeout 150`.
