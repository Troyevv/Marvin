# Marvin Server P1 · Debian 13 amd64

Инструкция для отдельного хоста с systemd 257, локальным диском и доверенным оператором. Сначала VM, затем Beelink. Реальная приёмка хоста ещё предстоит. Для первой установки достаточно трёх файлов поставки и двух независимо проверенных сумм. Внешнее подключение необязательно. Docker, n8n и Python 3.12 из репозитория ОС не нужны.

## 1. Получить проверенную поставку

Если пакет уже получен от доверенного сборщика, перейти к шагу 2. Для собственной сборки на отдельном Linux amd64 нужны Git, Bash, GNU tar, gzip, curl, unzip, сертификаты, uv (проверялось с 0.13.9), Python 3.12+ и systemd-analyze. Работать без root в чистой копии проверенного коммита. Для проверки нужен свободный 127.0.0.1:8766.

```bash
set -eu
test "$(git rev-parse HEAD)" = "${approved_commit:?}"
test -z "$(git status --porcelain)"
out=$(mktemp -d)/bundle
bash packaging/server/deploy/build.sh "$out"
bash packaging/server/deploy/verify.sh "$out"
cat "$out/SHA256SUMS"
```

[Сборка](../../../packaging/server/deploy/build.sh) берёт дерево Git, устанавливает серверный wheel с ограничениями из uv.lock в переносимый [CPython 3.12.14](https://github.com/astral-sh/python-build-standalone/releases/tag/20260929), проверяет SHA-256 Python, архива и бинарника [официального клиента v0.0.23](https://github.com/openai/tunnel-client/releases/tag/v0.0.23) по [P0](P0.md). [Проверка](../../../packaging/server/deploy/verify.sh) распаковывает пакет, проверяет синтаксис unit-файлов с временным путём к коду и запускает два процесса с тестовыми ключами и локальным HTTP peer. Ожидаются `tools/list OK` и `tools/call OK`.

Передать `install.py`, `marvin-server-<SHA>.tar.gz` и `SHA256SUMS` на хост в закрытый каталог root. Отдельно сверить Git SHA и обе суммы по доверенному каналу. Сам по себе файл сумм рядом с архивом не удостоверяет источник. Сохранить прежнюю поставку и суммы для отката.

## 2. Первая установка

Далее команды для Bash от root. Проверить права на каталоги, свободное место для кода, временной распаковки и копии БД. Имена marvin и marvin-tunnel, пути служб, каталоги данных и конфигурации должны быть свободны. Порт 8766 не публиковать, не настраивать прокси или перенаправление. Выделить хост без недоверенных локальных пользователей.

```bash
set -eu
test "$(cat /proc/1/comm)" = systemd
test "$(dpkg --print-architecture)" = amd64
apt-get update
apt-get install --no-install-recommends python3 ca-certificates curl passwd util-linux diffutils iproute2
ss -ltn 'sport = :8766'
df -h /opt /var/lib
```

В каталоге поставки задать `approved_commit`, `installer_sha`, `archive_sha` из независимого источника. При обновлении повторять этот блок с новыми значениями. Не запускать непроверенный скрипт даже для проверки архива.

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

[Установщик](../../../packaging/server/deploy/install.py) проверяет собственную копию архива, создаёт отдельных системных пользователей без входа и переключает ссылку current в /opt/marvin-server. Код и unit-файлы принадлежат root. Первичную привязку делает штатная команда rotate от marvin. Сохранить выведенный device_id вне хоста. Служба [Server](../../../packaging/server/deploy/marvin-server.service) работает от marvin, профиль /var/lib/marvin-server/state закрыт режимом 0700. Корневой каталог /etc/marvin-server имеет режим 0700, источники credentials — 0600. У каждого процесса своя копия marvin-route через LoadCredential=. Автономный mcp-route.key здесь не используется.

Успех означает готовность Core, политики, Gateway и loopback. Права закрыты до решения владельца. После первой установки ожидается disabled для marvin-tunnel.service. При прерванной подготовке не удалять созданные файлы, не принимать чужие UID и не создавать новый профиль поверх старого. Если профиль уже появился, сверить UUID и [привязку](P1-plan.md) до дальнейших действий.

## 3. Внешнее подключение только по решению владельца

Пропустить этот шаг при локальной проверке. Подключать только отдельно согласованный тестовый tunnel ID и его ограниченный runtime key. Не использовать рабочий туннель Windows, административный API-ключ или старую копию внешнего ключа. Любое изменение ID, секретов, параметров доступа или unit-файлов выполнять только после `systemctl disable --now marvin-tunnel.service`. Исключить одновременную работу второго оператора. Не запускать с трассировкой оболочки.

Пример первичного ввода на защищённой консоли. Для замены сначала вывести прежние файлы из конфигурации в закрытый архив оператора, отозвать устаревший ключ. Не перезаписывать существующие файлы.

```bash
set +x
set -euC
umask 077
cd /etc/marvin-server
systemctl disable --now marvin-tunnel.service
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

В tunnel.env допускается только идентификатор. [Клиент](../../../packaging/server/deploy/marvin-tunnel.service) читает оба ключа по путям file: из своего каталога credentials. Его диагностика доступна на закрытом Unix-сокете. Провести безопасный MCP smoke через согласованный профиль. Проверить negotiation и tools/list, при уже выданном server_read вызвать marvin_server_get_info и сверить UUID. При ошибке выполнить `systemctl disable --now marvin-tunnel.service`. Успешный запуск процесса не подтверждает доступность внешнего peer.

## 4. Обновление, повторная установка и откат

1. Сохранить прежние суммы и код, проверить актуальную копию вне хоста. Сохранить отдельно защищённые конфигурацию и идентификаторы, зашифрованные секреты и материалы аудита. Не заменять действующую политику содержимым копии. Проверить состояние обеих служб. Не менять конфигурацию во время обновления.
2. Выполнить блок проверки и установки из шага 2. Установщик снимает автозапуск и останавливает туннель до замены кода. Останавливает Server, запускает [снимок SQLite](../../../packaging/server/deploy/backup.py) прежним интерпретатором от marvin, включая завершённые записи WAL. Записать напечатанные device_id, путь и SHA-256 независимо и вынести копию в защищённое место. Отдельный снимок можно снять той же командой из шага 6 после остановки.
3. Ссылка current переключается на проверенную версию. Профиль остаётся на месте, повторной генерации секретов нет. Systemd ждёт /readyz через ExecStartPost. Только для ранее **enabled и active** туннеля с неизменными параметрами после готовности возвращаются запуск и автозапуск. Установщик сверяет файлы с моментом включения по ctime ссылки systemd и сравнивает их SHA-256 в памяти до и после обновления. Изменение unit-файлов поставки также оставляет вход отключённым. Это защита штатной процедуры при доверенных root и системных часах. Она не защищает от произвольной подмены диска.
4. Проверить шаг 5 и повторить согласованный MCP smoke. При отказе остановить внешний вход, проверить, какая версия активна. При недоступности самого systemd отдельно убедиться в остановке клиента. Не считать обновление транзакцией. Повторная установка не включит уже отключённый туннель.
5. Для отката **только кода** при совместимой схеме повторить шаг 2 с проверенными прежними файлами и суммами при отключённом туннеле. Сверить UUID и готовность. При несовместимости не форсировать запуск, использовать совместимую версию. Не возвращать автоматически данные даже при неудаче старта. После новых записей сохранить их отдельно и получить решение владельца перед откатом данных.

## 5. Диагностика

```bash
systemctl show marvin-server.service marvin-tunnel.service -p User -p ActiveState -p UnitFileState -p NRestarts -p Result
journalctl --no-pager -n 50 -u marvin-server.service -u marvin-tunnel.service
ss -ltnp 'sport = :8766'
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8766/healthz
curl --noproxy '*' -sS --max-time 3 -w ' HTTP %{http_code}\n' http://127.0.0.1:8766/readyz
curl --noproxy '*' --unix-socket /run/marvin-tunnel/health.sock -fsS --max-time 3 http://localhost/health
```

Последняя команда применима только к запущенному клиенту. Ожидать единственный слушатель на 127.0.0.1:8766. /healthz проверяет живой процесс. Для /readyz нужны HTTP 200, core, policy и gateway равные true, transport равный loopback. Отсутствие n8n допустимо. Поле tunnel в Core пока не отслеживает отдельный процесс. Проверять клиент и сквозную доставку отдельно. При 503 проверить политику, SQLite, владельцев, режимы и соответствие credential привязке. При исчерпании лимита запусков после устранения причины использовать `systemctl reset-failed marvin-server.service` и запустить Server. Не публиковать необработанные журналы, переменные окружения и содержимое credentials.

## 6. Остановка, копия и восстановление

Для планового перезапуска без замены данных достаточно перезагрузки ОС или штатного перезапуска служб с учётом их прежнего состояния. На boot обе включённые службы запускаются в заданном порядке. Для работы с данными отключить автозапуск обеих служб до завершения процедуры.

```bash
set -eu
systemctl disable --now marvin-tunnel.service
systemctl disable --now marvin-server.service
code=/opt/marvin-server/current
data=/var/lib/marvin-server
profile="$data/state"
cfg=/etc/marvin-server
server_python() { runuser -u marvin -- "$code/python/bin/python3.12" -IB "$@"; }
```

Для отдельной копии исправного профиля выполнить `server_python "$code/backup.py" "$profile"`. Для восстановления использовать проверенный снимок core.sqlite от того же устройства в отдельном каталоге marvin 0700, файл marvin 0600. Задать backup, device_id и sha256 по независимому учёту. Оценить потерю новых записей. Выбрать ровно один режим по [правилам recovery](P1-plan.md).

**SQLite с достоверными текущими БД и политикой** сохраняет только текущие права и привязку. При отказе не подменять файлы вручную.

```bash
server_python -m marvin.server.recovery --mode sqlite --profile "$profile" \
  --backup "${backup:?}" --device-id "${device_id:?}" --sha256 "${sha256:?}"
```

**Полная авария** требует закрыть все права, отдельно отозвать внешний ключ и убрать из /etc/marvin-server прежние control-plane и tunnel.env. Если подтвердить текущие отзывы нельзя, допустим только этот режим. Явно запросить новый маршрутный ключ и заменить источник только после успеха.

```bash
umask 077
keys=$(runuser -u marvin -- mktemp -d "$data/route.XXXXXXXX")
server_python -m marvin.server.recovery --mode full --profile "$profile" \
  --backup "${backup:?}" --device-id "${device_id:?}" --sha256 "${sha256:?}" \
  --new-route-key "$keys/new"
dd if="$keys/new" iflag=nofollow,nonblock of="$cfg/next" conv=excl bs=65 count=1 status=none
test "$(stat -c %s "$cfg/next")" = 64
grep -Eq '^[0-9a-f]{64}$' "$cfg/next"
mv -T "$cfg/next" "$cfg/marvin-route"
```

При прерывании сохранить закрытые файлы и каталог с более свежим аудитом. Для новой выдачи использовать новое имя по процедуре ротации. Не запускать .marvin-recovery-* и не возвращать его вручную. После успешного восстановления выполнить `systemctl enable --now marvin-server.service`, сверить UUID, readiness и аудит. После full проверить закрытые права, потребовать повторную выдачу владельцем. Не повторять задания с неопределённым исходом. Защитить или вывести из обращения временные копии ключей. Внешний доступ после full требует нового решения по шагу 3.

## 7. Что проверить на хосте

На чистой VM проверить первичную и повторную установку, разные UID, запрет чтения чужих профилей, ACL и реальную выдачу LoadCredential=. Сверить UUID, действующие и отозванные права после обновления, возврата к совместимому коду и обоих режимов восстановления. Проверить сбой readiness, SIGTERM, аварийное завершение, перезапуск, reboot и потерю питания. Проверить доступность с другого хоста только в пределах согласованной сети, отказ Docker/n8n, потерю сети и восстановление. С отдельного разрешения владельца проверить тестовый туннель, его автозапуск, отключение и отзыв. Зафиксировать A01–A04 и A13 по [SPEC](SPEC.md) и повторить на Beelink. Автоматические проверки не заменяют эти испытания.
