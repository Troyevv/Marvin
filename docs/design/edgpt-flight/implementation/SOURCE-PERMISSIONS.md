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
| **EDEXO** | [Решение X1](X1.md) использует опубликованные PolyForm Noncommercial и CC BY-NC-SA 3.0 в пределах личного некоммерческого применения. Для иных прав и фотографий требуется отдельная проверка. Черновик ниже не отправлялся. |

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

## X2 · Canonn и фотографии организмов

Проверка 13.12.2026. У [EDEXO](../../../../src/marvin/edgpt/edexo/LICENSE) разделы SCOPE и THE PHOTOGRAPHS исключают снимки из лицензий на данные и код. В [NOTICE, Species photographs](../../../../src/marvin/edgpt/edexo/NOTICE.md#species-photographs) перечислены 179 снимков авторов для EDEXO и 17 снимков ED-DSN. Договорённость владельца сети с EDEXO не распространяется на Marvin.

У Canonn [статья Fonticulua](https://canonn.science/codex/fonticulua/) и [исходные материалы](https://github.com/canonn-science/canonn.science/tree/a9ac300de441880629e2bc480f8eb70a8e644216/content/articles/fonticulua) позволяют сверять вид, цвет и подписи. В [форме Codex Samples](https://docs.google.com/forms/d/e/1FAIpQLSdtS-78k6MDb_L2RodLnVGoB3r2958SA5ARnufAEZxLeoRbhA/viewform) указано «include them in our tools». Подтверждения права на передачу снимков стороннему приложению не найдено. Лицензии на код Bioforge, EDMC-Canonn и логотипы CanonnMedia такого права не подтверждают. У SrvSurvey ссылки на общую коллекцию. Повторное использование клиентом не доказывает права на оригинал. Прямой доступ к сайту Canonn из проверяющей среды завершился таймаутом. Для путей статей использован репозиторий Canonn. Доступность сайта в браузере владельца требует проверки.

По решению владельца X2 разрешена кнопка внешней статьи рода. Она открывает адрес из фиксированного списка, без телеметрии, координат и идентификаторов игрока. Сайт видит обычный запрос браузера, включая выбранный род. Фоновой загрузки, встраивания и кэширования снимков нет. После получения разрешения отдельно проверить условия Frontier для игрового контента и объём разрешения каждого автора. Только затем добавлять снимки с подтверждённым соответствием и метаданными.

### Единый запрос Canonn на английском языке · черновик, не отправлен

**Subject — Permission for credited offline use of Canonn’s Elite Dangerous surface biology photographs in Marvin**

Hello Canonn Research Group,

I maintain Marvin, a personal, non-commercial desktop assistant for Elite Dangerous. I would like to help players recognise organisms on the surface using real in-game photographs. May I use the rights-cleared part of your Codex Samples surface biology collection in Marvin’s EDGPT field guide?

Could you confirm which contributors have authorised this reuse, whether you can grant it on their behalf, and which files or authors must be excluded? I would appreciate a single approved manifest or export with stable identifiers, genus, species, exact variant where known, image URL, photographer credit, original source link and applicable terms. Please also indicate any required Frontier acknowledgement or permissions that I must obtain separately.

I would like to keep a local offline copy and create resized previews. Please specify separately whether the permission covers private use, storage in the project repository, and packaging in non-commercial test builds or releases. If bundling is excluded, would a user-initiated download for local use be permitted, and under what caching and rate limits?

The guide would display the photographer’s chosen credit and link to Canonn and the original source. I will honour exclusions, corrections and removal requests. I do not intend to sell the images, use them to train models or present Marvin as an official Canonn or Frontier product.

Thank you for your time and for documenting these discoveries.
