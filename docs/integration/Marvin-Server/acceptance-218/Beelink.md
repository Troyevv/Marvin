# Marvin Server на Beelink с Debian 13

Инструкция для [приёмки #126](https://github.com/Troyevv/Marvin/issues/126) с исправлениями #218, плановым восстановлением #219 и изменениями [#220](https://github.com/Troyevv/Marvin/pull/220). Ветка испытаний не опубликована как релиз. Оставьте прежний Marvin, его профиль и подключение без изменений.

**Порядок для нового хоста** — подготовьте Debian, n8n и закрытые адреса, установите Server, подключите workflow, затем откройте туннель. До начала нужны доступ к консоли root, безопасное хранилище ключей и копий, два отдельных имени HTTPS и доступ владельца к Tunnels и плагинам. Если n8n пока не нужен, пропустите шаги 2 и 4. Каждый блок Bash запускайте в отдельной консоли или скрипте, если явно не указано продолжить тот же сеанс. При ошибке остановитесь. При выходе из Bash с set -e не теряйте путь к копии и используемый файл ключа.

## 1. Подготовьте компьютер

Установите Debian 13 amd64 с systemd и OpenSSH. Оставьте доступ к физической консоли. Проверьте часы, доступ в интернет, свободное место для образов Docker, архива, распаковки и снимков. Нужен отдельный хост без недоверенных локальных пользователей. Далее используется Bash от root.

**Зависит от Beelink и сети.** Выбор диска, прошивка, запуск при возврате питания, охлаждение, датчики, резервирование IP, DNS, доверенные сертификаты и правила домашней сети проверяются на месте. До настройки [VPN #180](https://github.com/Troyevv/Marvin/issues/180) работайте из домашней сети. Не открывайте в интернет SSH, локальный MCP, редактор n8n и формы управления. Прокси и перенаправления лаборатории переносить на Beelink не нужно.

В образе Debian Cloud уже есть Python 3, SSH и базовые утилиты. Установка пакетов с -y требует предварительной проверки списка. Установщик Marvin поставляет собственные Python и tunnel-client. Docker, Compose, GnuPG и n8n подготовьте отдельно.

```bash
set -eu
test "$(cat /proc/1/comm)" = systemd
test "$(dpkg --print-architecture)" = amd64
cat /etc/debian_version
uname -r
systemctl --version | head -1
systemctl is-active ssh
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3 ca-certificates curl passwd util-linux diffutils iproute2 openssh-server docker.io docker-cli docker-compose openssl tar gzip gpg gpg-agent pinentry-curses
systemctl enable --now docker
docker compose version
docker version --format '{{.Server.Version}}'
ss -ltn 'sport = :8766 or sport = :8767 or sport = :8768 or sport = :5678'
df -h /opt /var/lib
```

Должны быть видны версия 13.x, работающий SSH и свободные порты. На новом хосте имена marvin и marvin-tunnel и каталоги Marvin должны быть свободны. Если видите признаки прежней установки, сначала сохраните данные. В лаборатории APT обращался к официальному репозиторию trixie через временный прокси. Для дома нужен обычный работающий источник пакетов Debian.

## 2. Подготовьте n8n

Это отдельная часть развёртывания. Для неё требуются Docker Engine с Compose v2, зафиксированный [compose.yaml](../../../../packaging/server/n8n/compose.yaml), отдельный постоянный том, ключ шифрования и доверенные адреса HTTPS. На стенде версия n8n была 3.5.6, образ закреплён по digest. Проверьте версии движка и Compose. На VM с программной эмуляцией официальный образ потребовал стендовой поправки времени запуска runner. Переносить эту поправку на Beelink без диагностики не следует.

```bash
docker compose version
docker version --format '{{.Server.Version}}'
```

Для нового проекта создайте закрытый каталог /root/n8n с правами 0700. Положите туда compose.yaml из проверенной поставки и приведённый ниже lab.yaml со своими адресами. Сохраните оба файла. Нужна свободная подсеть без пересечений с LAN и VPN. Укажите постоянные адреса шлюза и контейнера. Оставьте 5678 на loopback. Разрешите управляющий порт 18767 только этому контейнеру. Предоставьте браузеру доступ по HTTPS к форме n8n через частный прокси с передачей исходного Host и к отдельному адресу владельца. Не открывайте редактор n8n. В примере оба адреса привязаны к loopback через защищённое соединение. Нужны раздельные сертификаты, точные имена, порты и доверие браузера. Для подписания изменений действуют дополнительные требования [P2-G](../P2-home.md), здесь включаем только чтение.

```yaml
services:
  n8n:
    environment:
      WEBHOOK_URL: "https://forms.home.arpa:19443/"
    networks:
      default:
        ipv4_address: 172.27.31.2
networks:
  default:
    ipam:
      config:
        - subnet: 172.27.31.0/28
          gateway: 172.27.31.1
```

Создайте ключ **один раз**. Для команд GPG подготовьте два разных длинных пароля в менеджере паролей. Введите пароль для ключа и затем для проверки при запросе GPG. Сохраните зашифрованный ключ отдельно от тома. Файл ключа внутри каталога 0700 должен читаться процессом n8n в контейнере. Проверяйте совпадение digest с compose.yaml.

```bash
set -euC
cd /root/n8n
umask 077
export N8N_KEY_FILE="$PWD/encryption_key"
openssl rand -hex 32 | tr -d '\n' > "$N8N_KEY_FILE"
chmod 0444 "$N8N_KEY_FILE"
set +C
set -o pipefail
gpg --no-symkey-cache --symmetric --cipher-algo AES256 -o encryption_key.gpg "$N8N_KEY_FILE"
gpg --no-symkey-cache -d encryption_key.gpg | cmp - "$N8N_KEY_FILE"
dc() { docker compose -f compose.yaml -f lab.yaml -p marvin-p2d "$@"; }
dc config --quiet
dc config --images
dc pull
docker image inspect --format '{{.Id}}' "$(dc config --images)"
dc up -d --pull never
dc port n8n 5678
```

Дождитесь HTTP 200 и состояния healthy. Команды чтения можно повторить после запуска runner.

```bash
curl --noproxy '*' -fsS --max-time 10 http://127.0.0.1:5678/healthz/readiness
docker inspect -f '{{.State.Status}} {{.State.Health.Status}}' marvin-p2d-n8n-1
```

## 3. Проверьте поставку и установите сервер

Получите ровно одну проверенную пару из одной сборки — install.py и архив marvin-server с SHA коммита в имени. Порядок [сборки из репозитория](../Deployment.md#1-получить-проверенную-поставку) предназначен для сборщика. Установочные команды выполняются в каталоге полученной пары. В переменные approved_commit, installer_sha и archive_sha внесите полный SHA коммита и две суммы SHA-256, полученные независимо от файлов. Не используйте сумму чужой пересборки. Проверяйте свежую сборку по её собственному доверенному манифесту.

```bash
set -eu
archive="marvin-server-${approved_commit:?}.tar.gz"
printf '%s  %s\n' "${installer_sha:?}" install.py "${archive_sha:?}" "$archive" | sha256sum -c -
/usr/bin/python3 -I install.py "$archive" "$archive_sha"
test "$(cat /opt/marvin-server/current/REVISION)" = "$approved_commit"
systemctl is-enabled marvin-server.service
systemctl is-active marvin-server.service
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8766/readyz
```

При первом запуске выберите **3** для сведений о сервере и инструментов n8n, затем подтвердите постоянные права словом **yes**. Чтение Linux и изменения через workflow остаются закрыты. Ожидайте обе отметки OK, сообщение о готовности с нужным SHA, enabled и active. В ответе /readyz поля core, policy и gateway должны быть true. До подключения n8n значение not_configured ожидаемо. Сохраните device_id. Проверьте, что он не меняется при следующих запусках.

**Если установка прервалась**, не трогайте ссылки и профиль. Повторите блок с той же парой файлов и суммами. При возобновлении до первичного выбора прав установщик не повторяет диалог. Сначала проверьте список прав. Следующий блок соответствует явному выбору 3 на новом хосте. Не выполняйте цикл при обновлении или когда права были отозваны.
```bash
set -eu
serverctl() { runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl "$@"; }
serverctl policy list
for grant in server_read server_workflow_catalog server_workflow_read server_operations; do serverctl policy grant "$grant" --scope always; done
```

## 4. Подключите workflow и внешний вход

### 4.1. Первичная настройка n8n и Marvin

1. Создайте владельца n8n. Отдельно заведите ограниченные ключи для workflow:read и workflow:list, разные секреты для просмотра и предложения регистрации, отдельные Basic Auth формы и Header Auth для бизнес-вызова. Не вставляйте секреты в JSON workflow. В редакторе привяжите credentials к соответствующим узлам.
2. Опубликуйте [контрольное чтение](../../../../packaging/server/n8n/workflows/echo_report.json). Убедитесь, что Header Auth проверяет X-Marvin-Workflow-Key. Запишите постоянный ID самого workflow и ID credential. Внесите разрешённые ID, адреса и alias в закрытую конфигурацию [P2-F](../P2-operations.md). Для чтения разрешите read_execution. Оставьте изменения выключенными до отдельной проверки.
3. Подготовьте данные владельца, сертификат и закрытый ключ по [однократной настройке P2-G](../P2-home.md#однократная-настройка-стенда). Серверу нужны права на чтение этих файлов под marvin. Каталог настроек имеет режим 0700, файлы 0600. Первичная инициализация каталога workflow и обычный запуск различаются. Существующий каталог нельзя создавать заново.
4. Импортируйте [Инструменты Marvin](../../../../packaging/server/n8n/marvin-tools.json). Для «Инструменты Marvin» и «Результат» назначьте один Basic Auth. Для «Список», «Состояние», «Готовность» и «Статус заявки» задайте Header Auth с токеном manage-read, для «Предложение» используйте отдельный manage-propose. Оба передаются как Bearer в Authorization. В управляющих HTTP Request замените 127.0.0.1:18767 на 172.27.31.1:18767 или выбранный шлюз Docker. Сохраните форму. После запуска управляющего слушателя опубликуйте её и сохраните адрес /form/marvin-tools в закладках.

Подготовьте каталог /var/lib/marvin-server/settings. Проверьте наличие settings.json, manage-read, manage-propose, workflow-read, workflow-list, webhook-echo, owner-verifier, owner.crt и owner.key. Токены записывайте без перевода строки. Полное содержимое settings.json для контрольного чтения показано ниже. Замените оба ID и UID реальными значениями. Для operator_uid укажите UID пользователя marvin. В примере доступ со стороны браузера идёт через защищённый проброс к loopback.

```json
{
  "operator_uid": 1000,
  "operator_socket": "/var/lib/marvin-server/operator.sock",
  "management_host": "172.27.31.1",
  "management_peer": "172.27.31.2",
  "management_port": 18767,
  "n8n_port": 5678,
  "allowed_ids": ["ID_WORKFLOW"],
  "header_ids": {"echo": "ID_CREDENTIAL"},
  "read_execution": true,
  "browser": {
    "bind": "127.0.0.1",
    "origin": "https://marvin.home.arpa:18443",
    "n8n_origin": "https://forms.home.arpa:19443"
  }
}
```

Выполняйте блок только для первой настройки с подготовленными файлами, до выдачи внешнего доступа. Дождитесь n8n=running на временном и постоянном запуске. При ошибке сохраните журналы. Повторная инициализация существующего каталога недопустима.

```bash
set -eu
umask 077
cd /var/lib/marvin-server
chown -R marvin:marvin settings
chmod 700 settings
chmod 600 settings/*
systemctl stop marvin-tunnel marvin-server
code=/opt/marvin-server/current
test ! -e state/workflows.json
test ! -e /etc/marvin-server/administration.env
systemd-run --unit=marvin-accept-provision -p User=marvin -p Group=marvin -p UMask=0077 -p LoadCredential=marvin-route:/etc/marvin-server/marvin-route "$code/python/bin/python3.12" -IB -m marvin.server --systemd --profile "$PWD/state" --workflows "$PWD/settings" --provision-workflows
for i in {1..100}; do
 if curl --noproxy '*' -fs --max-time 3 http://127.0.0.1:8766/readyz | grep -q '"n8n":"running"'; then break; fi
 sleep 2
done
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8766/readyz
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8766/readyz | grep -q '"n8n":"running"'
systemctl stop marvin-accept-provision
test -s state/workflows.json
printf 'MARVIN_WORKFLOWS_DIRECTORY=%s/settings\n' "$PWD" > /etc/marvin-server/administration.env
chmod 600 /etc/marvin-server/administration.env
systemctl start marvin-server
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8766/readyz
```
**Регистрация.** Из формы выберите «Зарегистрировать», найдите опубликованный workflow, заполните описание и параметры. Для echo_report выберите «Чтение», вход label типа строка, выход label типа строка и count типа целое. Добавьте второй выход через «Добавить параметры». На отдельном адресе владельца проверьте эффект, ID, схему входа и результата. Подтвердите только своё чтение. Вернувшись в форму, сверьте итог в «Мои инструменты». Не открывайте повторную заявку при потере страницы результата.
Для проверки после шага 4.2 в ChatGPT проверьте каталог и схему. Для опубликованного чтения передайте тестовую метку и сверьте результат с журналом n8n. Если клиент кэширует новые именованные инструменты, используйте маршрутизацию по текущей схеме, когда она доступна. При обновлении чтения сохраните ID и путь, поставьте регистрацию на паузу, дождитесь завершения активных вызовов и выполните [проверку совместимости](../P2-home.md#обновление-чтения-на-месте).

### 4.2. Подключите отдельный Secure MCP Tunnel

В [Tunnels](https://platform.openai.com/settings/organization/tunnels) свяжите организацию и нужный workspace. Создайте отдельное подключение сервера. Для создания нужны права Tunnels Read и Manage. В [API keys](https://platform.openai.com/settings/organization/api-keys) заведите отдельный Restricted key с Tunnels Read и Use. Подробности есть в [руководстве OpenAI](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels).

Выполните следующий блок только при **первом подключении**, в защищённом интерактивном терминале. Введите ID своего туннеля, затем ключ по запросу. Скрытый ввод ключа и права файлов проверены в отдельном каталоге со стендовой строкой. На стенде реальные реквизиты поступили через защищённую форму. Если файлы уже существуют, остановитесь и выясните их происхождение. Не включайте запись сеанса.

```bash
set +x
set -euC
umask 077
cd /etc/marvin-server
systemctl disable --now marvin-tunnel.service
test ! -e tunnel.env
test ! -e control-plane
read -r -p 'Tunnel ID > ' tid
[[ "$tid" =~ ^tunnel_[A-Za-z0-9_-]{1,128}$ ]]
printf 'CONTROL_PLANE_TUNNEL_ID=%s\n' "$tid" > tunnel.env
systemd-ask-password -n 'Runtime key' > control-plane
test -s control-plane
set +C
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8766/readyz
systemctl start marvin-tunnel.service
systemctl enable marvin-tunnel.service
```

В [ChatGPT Plugins](https://chatgpt.com/plugins) откройте «+» → Add custom MCP server → Tunnel. Выберите созданный туннель, приватный доступ и No authentication для этого подключения. Ключ остаётся на сервере. Обязательный локальный секрет маршрута создаёт установщик. Никому не передавайте содержимое marvin-route.

В новом чате выберите только серверный плагин. Попросите вызвать marvin_list_devices, показать идентификатор сервера и получить схему marvin_server_get_info. Сверьте device_id из шага 3. Состояние службы и опрос OpenAI по отдельности не подтверждают выполнение инструмента. Запущенный внешний tunnel-client может работать при tunnel=not_configured в /readyz.

## 5. Подключите ПК, затем ноутбук

1. Установите на каждом компьютере Desktop с поддержкой P5 и клиент OpenSSH. Нужны два разных профиля. Синхронизируйте часы, проверьте частный IP сервера и отпечаток ключа хоста Ed25519 на его консоли.
2. В «Настройки → Подключение» выберите «Подключить Marvin Server». Дайте ПК узнаваемое имя и скопируйте открытый запрос. В каталоге проверенной поставки на Debian выполните следующую команду.

```bash
/usr/bin/python3 -I install.py --desktop
```

3. Введите +, вставьте запрос. Сверьте название, ID и отпечаток ключа компьютера. Перенесите секретный ответ непосредственно в тот же профиль. Очистите буфер обмена. При расхождении отпечатков остановитесь.
4. Укажите частный адрес сервера, сверьте отпечаток хоста и дождитесь подключения. Выберите Server Connected. Проверьте имя и device_id в чате. Повторите шаги с ноутбуком. Не копируйте профиль первого ПК. [Подробнее о сопряжении](../P4.md).
5. Попросите повторно вызвать marvin_list_devices без Refresh. Отдельно запросите состояние каждого устройства по ID. Выключите ноутбук. Убедитесь, что вызов к нему не выполняется на ПК. После включения должен вернуться тот же ID. Для возврата к прямому подключению выберите Standalone. Сохраните локальные настройки туннеля. Порядок [переключения режима](../P5.md) требует живой проверки на Windows.

## 6. Настройте Dot на каждом устройстве

Выберите режим подключения до выдачи согласий. Проверьте, что включён Dot и разрешены нужные локальные источники. В тестовом чате выбирайте серверный плагин и ровно один device_id. Для каждого канала проверьте запрос локального согласия на том устройстве, которое должно отправлять события.

| Канал | Что проверить |
| --- | --- |
| Запросы | Отправьте различающиеся вопросы. Убедитесь, что каждый ответ появился только у своего вопроса. |
| Брифинги | Запросите брифинг. Подтвердите приём и проверьте его состояние на исходном компьютере. |
| Значимые события | Разрешите нужные категории. Проверьте событие и переход к его контексту на исходном устройстве. |

Отзовите одну тестовую подписку, проверьте вторую и удалите остальные тестовые подписки. При смене режима проверьте согласия заново. Не переносите адрес или полномочия между компьютерами. Доставка в реальный ChatGPT с финальной сборки пока не принята.

## 7. Проверьте запуск без ПК

Сохраните работу, выключите оба Desktop и перезагрузите Debian из консоли. После входа проверьте состояние.

```bash
systemctl is-enabled marvin-server marvin-tunnel
systemctl show marvin-server marvin-tunnel -p Id,ActiveState,NRestarts,Result
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8766/readyz
curl --noproxy '*' -fsS --max-time 10 http://127.0.0.1:5678/healthz/readiness
```

Ожидайте enabled, active, success, готовность ядра и доступность n8n. Запросите в чате сведения о сервере и контрольное чтение с новой меткой. Включите по одному ПК, сверьте ID и доступность обоих. Правила питания, доступность после сна и работа с VPN проверяются отдельно на физическом хосте.

Для чтения состояния Linux в текущем сеансе владелец может явно открыть временные права. Команды выполняются от root. Не заменяйте ими уже действующие постоянные права, если хотите их сохранить.

```bash
serverctl() { runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl "$@"; }
serverctl policy list
serverctl policy grant server_system_read --scope session
```

Административные команды требуют [отдельного подключения и закрытой страницы владельца](../Linux-shell.md). Не передавайте административный доступ обычному плагину. При подготовке root-операции проверяйте на отдельном адресе подписи весь скрипт, параметры и целевой сервер. Для отмены используйте номер операции. После обрыва сначала проверьте её состояние и эффект. Отмена не откатывает уже выполненное действие.

## 8. Совместная копия Core и n8n

Этот вариант рассчитан на штатный локальный том Docker и SQLite, исходную конфигурацию из шага 2 и доверенный хост. Перед копированием закройте доступ к формам, Desktop и административным сеансам, приостановите внешние источники workflow, дождитесь завершения запусков и разберите неизвестные результаты. Если это невозможно, не планируйте автоматическое возобновление. Проверяйте также активные расписания в n8n. Убедитесь, что других потребителей тома нет. Зафиксируйте отдельно действующие публикации, ID, версии, права и отзывы.

При повторных копиях после перехода на восстановленный том используйте его фактическую конфигурацию из шага 10 и сохраните также recovered.yaml. Не переключайтесь на прежний том. Команды ниже относятся к первой копии. Пароль для data.tar.gpg должен отличаться от пароля key.gpg.

```bash
set -euo pipefail
umask 077
cd /root/n8n
export N8N_KEY_FILE="$PWD/encryption_key"
dc() { docker compose -f compose.yaml -f lab.yaml -p marvin-p2d "$@"; }
code=/opt/marvin-server/current
profile=/var/lib/marvin-server/state
server_python() { runuser -u marvin -- "$code/python/bin/python3.12" -IB "$@"; }
copy=$(mktemp -d /var/tmp/marvin-copy.XXXXXXXX)
systemctl disable --now marvin-tunnel.service
systemctl disable --now marvin-server.service
dc stop n8n
cid=$(dc ps -aq n8n)
test "$(docker inspect -f '{{.State.Status}}' "$cid")" = exited
server_python "$code/backup.py" "$profile" | tee "$copy/core.txt"
docker cp -a "$cid:/home/node/.n8n/." - |
  gpg --no-symkey-cache --symmetric --cipher-algo AES256 -o "$copy/data.tar.gpg"
gpg --no-symkey-cache --symmetric --cipher-algo AES256 -o "$copy/key.gpg" "$N8N_KEY_FILE"
cp compose.yaml lab.yaml "$copy/"
(cd "$copy" && sha256sum *.gpg *.yaml core.txt > SHA256SUMS && sha256sum -c SHA256SUMS)
gpg --no-symkey-cache -d "$copy/data.tar.gpg" | tar -tf - | grep -E '(^|/)database.sqlite$'
gpg --no-symkey-cache -d "$copy/key.gpg" | cmp - "$N8N_KEY_FILE"
printf 'copy=%s\n' "$copy"
```

Сохраните весь каталог copy и весь каталог снимка, указанный в backup, включая workflows.json. Отдельно запишите доверенные суммы SHA-256, device_id, пути и workflows_sha256. Перенесите копии на защищённый носитель, храните архив ключа отдельно и проверьте чтение. Временный каталог на том же диске не защищает от потери компьютера. В копию Docker входят настройки n8n, credentials и workflow. Снимок Core не заменяет резервирование каталога settings, сертификатов, учётных данных, параметров systemd и SSH. Защитите их отдельно. Старый реестр Desktop и политику поверх текущих не копируйте.

Для продолжения на исходном томе после копии в этом же сеансе запустите n8n. Проверьте готовность по шагу 2, затем запустите Server. Открывайте туннель по шагу 9 только после проверки.

```bash
dc up -d --pull never
```


```bash
systemctl enable --now marvin-server.service
```

## 9. Обновление и повторная установка

Сохраните прежнюю проверенную поставку. Для новой повторите шаг 3 с новыми суммами. Во время обычного обновления установщик самостоятельно останавливает службы и сохраняет снимок. Начальный выбор прав повторять не нужно. Если перед этим вы вручную отключили автозапуск или изменились unit-файлы, проверьте доступ отдельно. При сохранённых реквизитах и подтверждённом решении владельца верните внешний вход без повторной записи ключа.

```bash
systemctl start marvin-tunnel.service
systemctl enable marvin-tunnel.service
```

Сверьте SHA, ID, права, список workflow, ID обеих машин и результаты контрольного чтения. При ошибке SHA оставьте прежнюю поставку и получите правильную пару файлов. Если установка остановилась после публикации, сначала выясните активную версию. Не удаляйте .next и не подменяйте current. Выполняйте только подходящую процедуру [возобновления](../Deployment.md#если-публикация-прервалась). Автоматический откат при любом сбое не гарантирован.

## 10. Плановое восстановление на том же хосте

**Условия допуска.** Нужен заведомо актуальный работающий Core, непрерывная история, прежняя привязка ключа и доверенная политика. Если утрачено доверие к текущим данным, остановитесь. Не загружайте старую VM для получения отметки остановки. Совпадение хешей и integrity_check не доказывают свежесть. Уровень 2 отсутствует. [Аварийная процедура](../Deployment.md#обычная-остановка-и-аварийное-восстановление) не открывает каталог автоматически.

Сохраните исходное состояние отдельно. Закройте все входы, как в шаге 8. Сверьте время копий, изменения публикаций и credentials, возможные побочные эффекты, отозванные доступы и незавершённые операции. При расхождении либо риске повторного запуска не запускайте старый n8n. Контроль истории #219 касается Core, он не проверяет свежесть всего тома n8n. Пример рассчитан на отсутствие изменений в n8n с момента копии и на сохранённый исходный ключ для сверки. Тест восстановления полного тома выполняйте с изолированными целями.

### 10.1. Сверьте Core до остановки

В первой консоли root задайте copy, backup, device_id, sha256 и workflows_sha256 из проверенных записей шага 8. Каталог снимка должен принадлежать marvin с правами 0700, файлы 0600. Проверьте манифест по независимой записи. Не выполняйте файл core.txt как скрипт.

```bash
set -euo pipefail
umask 077
cd /root/n8n
export N8N_KEY_FILE="$PWD/encryption_key"
dc() { docker compose -f compose.yaml -f lab.yaml -p marvin-p2d "$@"; }
code=/opt/marvin-server/current
profile=/var/lib/marvin-server/state
server_python() { runuser -u marvin -- "$code/python/bin/python3.12" -IB "$@"; }
(cd "${copy:?}" && sha256sum -c SHA256SUMS)
systemctl disable --now marvin-tunnel.service
systemctl disable marvin-server.service
server_python -m marvin.server.recovery --mode sqlite --wait-stop --profile "$profile" --backup "${backup:?}" --device-id "${device_id:?}" --sha256 "${sha256:?}"
```

Только после сообщения «Экземпляр зафиксирован» во второй консоли root выполните

```bash
systemctl stop marvin-server.service
```

Вернитесь в первую консоль. Сохраните прежний профиль по указанному программой пути. При ошибке, отсутствии подтверждения или needs_review прекратите процедуру. Оставьте вход закрытым. Не выполняйте повторную инициализацию и не повторяйте операции с неизвестным результатом. Без --wait-stop обычный режим sqlite оставляет каталог закрытым.

Продолжайте только после «Каталог workflow сверен». В первой консоли проверьте каталог.

```bash
printf '%s  %s\n' "$workflows_sha256" "$profile/workflows.json" | sha256sum -c -
```

### 10.2. Восстановите n8n в новый том

Если n8n исправен и достаточно восстановить Core, оставьте действующий n8n и перейдите к проверке. Для восстановления из совместной копии продолжайте в той же первой консоли. Сохраните исходный том. Команда rm ниже удаляет только остановленный контейнер. Не используйте down -v. Перед запуском проверьте соответствие адресов и доверенных сумм. Не распаковывайте посторонние архивы.

```bash
(cd "${copy:?}" && sha256sum -c SHA256SUMS)
cmp compose.yaml "$copy/compose.yaml"
cmp lab.yaml "$copy/lab.yaml"
test ! -e recovered.yaml
test ! -e recovered_key
dc stop n8n
old=$(dc ps -aq n8n)
test "$(docker inspect -f '{{.State.Status}}' "$old")" = exited
gpg --no-symkey-cache -o recovered_key -d "$copy/key.gpg"
cmp recovered_key "$N8N_KEY_FILE"
chmod 0444 recovered_key
new="marvin-p2d-restored-$(openssl rand -hex 8)"
printf 'volumes:\n  data:\n    name: %s\n' "$new" > recovered.yaml
test -z "$(docker volume ls -q --filter "name=^$new$")"
dc rm -f n8n
export N8N_KEY_FILE="$PWD/recovered_key"
dc() { docker compose -f compose.yaml -f lab.yaml -f recovered.yaml -p marvin-p2d "$@"; }
dc create --pull never n8n
cid=$(dc ps -aq n8n)
test "$(docker inspect -f '{{.State.Status}}' "$cid")" = created
test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/home/node/.n8n"}}{{.Name}}{{end}}{{end}}' "$cid")" = "$new"
gpg --no-symkey-cache -d "$copy/data.tar.gpg" | docker cp -a - "$cid:/home/node/.n8n"
```

Убедитесь в наличии ожидаемых данных до старта. Не продолжайте при любой ошибке расшифровки, копирования или различии ключей. Сохраните имя нового тома, recovered.yaml и путь к recovered_key. Во всех последующих сеансах используйте именно этот ключ и все три файла Compose из последнего определения dc. Прежний том оставьте отключённым.

```bash
dc up -d --pull never
```

### 10.3. Проверьте доступы

Дождитесь готовности n8n по шагу 2. Убедитесь, что опубликованы те же версии с теми же ID и действующими credentials. Проверьте состояние и права.

```bash
systemctl enable --now marvin-server.service
systemctl is-active marvin-server.service
curl --noproxy '*' -fsS --max-time 5 http://127.0.0.1:8766/readyz
runuser -u marvin -- /opt/marvin-server/current/marvin-serverctl policy list
```

Сверьте device_id, сохранённые отзывы, редакции workflow и карточку чтения в форме. Не создавайте новую регистрацию. Убедитесь, что прежняя регистрация выполняет контрольное чтение. Верните только ранее разрешённые подключения по шагу 9 и повторите проверку через плагин. При потере ответа на изменение проверяйте исходный ID операции, не создавайте новый запрос.

## 11. Если что-то пошло не так

| Признак | Действие |
| --- | --- |
| Assertion failed при запуске | Проверьте наличие и непустое содержимое обязательных файлов, владельца и режим доступа. Не печатайте файлы. Сначала устраните причину, затем запустите службу. |
| Server долго запускается | Сверьте состояние и NRestarts. На эмуляторе распаковка большого образа замедляла первый запуск. Дождитесь окончания операции и проверьте /readyz перед повторной установкой. |
| 403 на MCP | Сверьте комплект поставки, выбранный туннель и привязку локального секрета. Запрос к /mcp без секрета должен быть отклонён. Не отключайте проверку заголовков. |
| Связь есть, нужного инструмента нет | Проверьте права, источник, режим Desktop и свежую схему целевого ID. Административные команды закрыты в обычном маршруте. |
| stale_revision | Заново получите схему и проверьте смысл операции. Не повторяйте изменение вслепую. |
| workflow_publication_unverified | Проверьте готовность n8n, действующую публикацию и раздельные права API. Убедитесь, был ли отправлен POST. |
| n8n degraded после восстановления | Оставьте каталог закрытым до сверки. Не инициализируйте его заново поверх существующих данных. |
| Desktop недоступен | Проверьте частный адрес, OpenSSH, время, режим, локальные разрешения и отзыв. Не соглашайтесь на другой отпечаток без независимой проверки. |
| needs_review | Сверьте фактический результат на исходном устройстве и в Operations или Jobs. При неизвестном результате повторное изменение опасно. |
