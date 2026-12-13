# Spansh и EDExo · каналы связи, разрешения и черновики

**12.12.2026 · для согласования владельцем. Сообщения не отправлялись.**

## Подтверждённые каналы

| Автор | Канал и допустимый способ начать диалог |
|---|---|
| **Cmdr Spansh** | Главная страница сервиса через меню поддержки ссылается на официальный профиль автора на Patreon. Публичная страница профиля проверена, возможность личного сообщения без подписки не установлена. Репозиторий схем ведётся аккаунтом `spansh`, его Issues доступны для публичных технических вопросов. Для лицензионного запроса предпочтительно уточнить на официальном канале автора, как получить письменный ответ в частном порядке. Подтверждённого опубликованного почтового адреса для лицензионных запросов не найдено. [Spansh](https://spansh.co.uk/) · [Профиль Cmdr Spansh](https://www.patreon.com/spansh) · [Issues репозитория схем](https://github.com/spansh/elite_dangerous_schemas/issues) |
| **Bahuckel / EDEXO** | Официальная форма автора прямо принимает вопросы по лицензированию, в форме есть проект **EDEXO**. На той же странице опубликован `support@bahuckel.com`. GitHub Issues подходят для публичных технических вопросов. [Форма и email](https://bahuckel.com/contact) · [Проект](https://bahuckel.com/projects/edexo-compare) · [EDEXO Issues](https://github.com/bahuckel/EDEXO/issues) |

## Что должно быть подтверждено до выпуска

| Зависимость | Что проверить по ответу |
|---|---|
| **Spansh E1/E2** | Поддерживаемый сторонний интерфейс для станций. Обсудить JSON `POST /stations/search` и `GET /station/{marketId}`, поля `searchable_fields`, `sortable_fields`, `field_values`, ограничения частоты/размера и способ уведомления о смене схемы. Подтвердить отображение, сравнение и выдачу результатов владельцу через MCP, правила кэширования в RAM/SQLite, offline-показ с датой, атрибуцию, тестовые fixtures и передачу только минимальной опоры. Актуальный OpenAPI не описывает полностью фильтрованный POST. [Spansh OpenAPI](https://docs.spansh.co.uk/) |
| **Spansh E3+** | Аналогично для `GET` системы/тела и `POST /systems/search`, `/bodies/search`, верфи и допустимых фильтров. Официальный допуск не выводится из того, что запрос работает в браузере. Полные выгрузки галактики не входят в проект. |
| **EDEXO** | Транзитивный список исходников и зафиксированный коммит. Для текущего кода PolyForm Noncommercial нужно отдельное совместимое разрешение на порт и MIT-поставку либо использование разрешённой части MIT-тега 1.2.20. Данные CC BY-NC-SA 3.0 и исключения оцениваются отдельно от кода. Нужно право на конкретные поля каталога, цены, дистанции, выбранные таблицы, перевод и поставку, в том числе гарантии прав сторонних источников. Для тестовых наборов получить явные условия. Фото и игровые изображения исключены из первого запроса. [LICENSE](https://github.com/bahuckel/EDEXO/blob/75ee7e819dc46a629426e848010b869aed87fc36/LICENSE) · [MIT-тег](https://github.com/bahuckel/EDEXO/blob/6e536f334dea9ba64f250001c5a50dbbffc6d893/LICENSE) · [Лицензия данных](https://github.com/bahuckel/EDEXO/blob/75ee7e819dc46a629426e848010b869aed87fc36/data/LICENSE-DATA.txt) · [NOTICE](https://github.com/bahuckel/EDEXO/blob/75ee7e819dc46a629426e848010b869aed87fc36/NOTICE.md) |

**Независимая работа.** От разрешений Spansh не зависят локальный каталог наблюдений, типы и идентичность, текущая и ручная опора, поиск по локально известным станциям, личная история, избранное, разрешённые Inara-ссылки и навигационное чтение. Владелец разрешил личное тестирование [E1](../../../integration/EDGPT-E1.md) и [E2](../../../integration/EDGPT-E2.md) при отсутствии обнаруженного прямого запрета. Подтверждённый интерфейс для распространения остаётся открытым вопросом. После энциклопедии от EDExo не зависят FSS/DSS, подтверждения ScanOrganic, текущая стадия проб, валидное вычисление положения, реальные продажи, exp ledger и восстановление истории. Нормы разнесения, справочные оценки, условия появления и алгоритмический прогноз включаются по мере подтверждения прав и качества. EDSM рассматривается отдельно при измеренном пробеле.

## English draft · Spansh

**Subject — May Marvin EDGPT use Spansh station search?**

Hi Cmdr Spansh,

We’re building an on-demand station finder for [Marvin EDGPT](https://github.com/Troyevv/Marvin), an MIT-licensed Elite Dangerous companion. The first release would search for station services, material traders and outfitting. We’d like to use Spansh with your permission.

Is JSON `POST /stations/search` supported for third-party tools, along with station details and filter metadata? Could you share your preferred endpoints, request limits and attribution? We’d also like to confirm whether we may keep a small local cache with original timestamps, show results offline and return the same results to the player’s authorized MCP client.

Requests would contain only the selected reference system and relevant filters. We won’t send player journals or mirror the galaxy database. If there’s a better channel for discussing integration terms, please point us there.

Thanks for maintaining Spansh,

[Name] · Marvin EDGPT

## English draft · EDEXO

**Subject — Reusing a small EDEXO exobiology subset in Marvin**

Hi Bahuckel,

We’re working on exobiology in [Marvin EDGPT](https://github.com/Troyevv/Marvin). We’d like to reuse your tested FSS/DSS matching rules and a small offline catalog of species, payouts and sample distances, with credit and a pinned version.

Marvin is MIT-licensed. We saw the current code and data terms and the older MIT tag. Which version and files would you recommend? Would you consider allowing us to port that small code subset to Python and distribute it with Marvin, and to ship the selected data under terms we can document separately? Please flag any upstream rights we should clear directly. A few test cases or a recommended parity check would help us keep the results faithful.

We don’t plan to bundle the EDEXO app, photos or galaxy-wide datasets. We’d be happy to agree on the exact files and attribution first.

Thanks,

[Name] · Marvin EDGPT

## Личная приёмка E3

Владелец согласовал поиск по действию пользователя через существующее согласие Command или Command + MCP. Внешний доступ по умолчанию выключен. Для системы разрешены до трёх обращений к Spansh — `GET /search/systems?q=…`, `GET /system/{id64}`, `POST /bodies/search` с единственным `system_id64`. Для верфи разрешён прежний `POST /stations/search` с фильтром `ships.name`. За границы ПК выходят имя или ID системы и фильтры поиска. Фильтры тела применяются локально. Обход внешних страниц, фоновое обновление, запись ответов на диск и EDSM в E3 отсутствуют.

Это решение владельца для личного тестирования. Официального разрешения поставщика на использование внутренних POST и распространение не установлено. Для выпуска сохраняется проверка выше. При прямом запрете внешние запросы прекращаются. Наблюдения и ограничения приведены в [протоколе E3](../../../integration/EDGPT-E3.md).
