# Проект MCP и событий · Steam v1

Имена и типы ниже предназначены для согласования. PR 1 публикует реальные схемы и примеры из валидируемых моделей, добавляет проверки wire-level через внешний MCP клиент. Удалённые инструменты тонкие и читают уже собранную локальную проекцию. Они не начинают опрос Steam, внешнюю доставку или изменение настроек. `annotations.readOnlyHint=true` дополняет серверную проверку. Идентификатор и права устройства берутся из текущего штатного endpoint/адресного вызова. Перед сериализацией повторно проверить generation при изменении допуска.

## Типы и правила чтения

- Входы закрытые (`additionalProperties:false`). `app_id` — целое uint32 >0; `game_key` — строка `steam:<app_id>` или `local_shortcut:<opaque-id>`, максимум 96 символов. `steam_id` и GID поставщика при необходимости строки десятичных цифр, чтобы исключить потерю uint64 в JS. SteamID персонального аккаунта в MCP не нужен. `account_ref` — непрозрачный идентификатор scope, при смене аккаунта меняется. `device_id` — UUID платформы. Дата/время — ISO 8601 UTC, `country` — ISO 3166-1 alpha-2, `currency` — ISO 4217.
- `Fact<T>` — объект `{value:T|null, reason:null|not_reported|privacy_limited|unsupported|unavailable|not_observed, evidence:Evidence|null}`. `value=null` требует reason; иначе reason=null. `Evidence={source,source_at,observed_at,url}`, `source` из `steam_web,steam_store,steam_wishlist,steam_news,steam_rss,steam_local,windows_process`, `source_at`/url nullable. `observed_at` — когда получен успешный факт. Длительности сессий в целых секундах, lifetime Steam в минутах, проценты 0–100. Enum либо явное `unknown` со смыслом; отсутствие всегда различимо.
- `Money={minor:int>=0,currency:string,scale:int 0..3}` означает `minor / 10^scale`. Для KZ подтверждённый `507200` → `{minor:507200,currency:"KZT",scale:2}` (5 072,00 KZT). Пример JPY: `{minor:1400,currency:"JPY",scale:0}` после проверки правил Steam в [исследовании](Steam-sources.md). `Price={country,currency,current:Money,reference:Money|null,discount_pct:int|null,previous_observed:Money|null,previous_observed_at:datetime|null,observed_at:datetime,offer:base_game}`. Сравнение валют и стран не допускается. Отсутствие цены — null с reason; free-to-play — отдельный `availability`, цена 0 только при подтверждённой семантике.
- Каждый ответ `{schema_version:1,device_id,account_ref,status,data,sources,next_cursor}`. `status=ok|partial|unavailable`. `sources` — массив `{source,state,observed_at,last_attempt_at,retry_at,reason}`, поля времени nullable, `state=fresh|stale|privacy_limited|offline|rate_limited|invalid_credentials|unverified|disabled|not_observed`. `reason` краткий проверяемый код без вывода сырых данных. Полный пустой список — `status:ok,data:[]` при подтверждённом покрытии; блокировка либо недоказанная пустота — `data:null` или `partial` для многосоставного ответа. В пагинируемых ответах курсор привязан к scope, ревизии и нормализованному запросу; TTL 10 мин предложен для согласования. `limit` 1–100, по умолчанию 25. Детерминированная tie-break сортировка по ключу; при изменении снимка `cursor_expired` с требованием начать с первой страницы. Стабильный replay сохраняет результат в пределах той же ревизии и разрешения.
- Ошибки MCP: `invalid_argument` (валидация, неправильный диапазон/фильтр), `permission_denied` (отключено/отозвано/не тот scope), `not_found` (отсутствует в доступной проекции), `cursor_expired`, `unavailable` (владелец сервиса не готов). Ошибки источника обычно в `sources`, без raw body и credential. Предлагаемые права `steam_library_read`, `steam_activity_read`, `steam_wishlist_read`, `steam_news_read` с владельцем и semantic revision. `steam_status` доступен при активном модуле и хотя бы одном Steam grant, возвращает статусы только соответствующих разделов.

## Методы

| Метод | Входы и ограничения | `data`, права и назначение |
|---|---|---|
| `steam_status` | `{}` | `{library,activity,wishlist,news,store}` как map с известными ключами, значения `SourceStatus[]` или null по праву. `{country,language}` при праве на wishlist/Store-контекст. Сводка готовности от локальной ревизии |
| `steam_list_library` | optional `query` ≤120, `genre,category` uint32, `installed` bool, `played=any\|never\|played`, `sort=title\|last_played\|playtime` default last_played, `direction=asc\|desc` default desc, `limit,cursor` | `LibraryGame[]`. `steam_library_read`. Название без учёта регистра. При фильтре unknown исключается с указанием partial, если фильтр зависит от неполного источника |
| `steam_get_game` | `game_key` required; optional `include_achievements=false`, `achievement_after` opaque cursor, `achievement_limit` 1–100 default 25, `include_price=false`, `include_display_estimate=false` (требует `include_price`) | `{metadata:GameMetadata,library:LibraryGame\|null,achievements:AchievementPage\|null,price?:Fact<Price>,display_estimate?:RubEstimate\|null}`. Цена из кэша активной витрины выдаётся с `steam_wishlist_read`. `steam_library_read` для owned, для local_shortcut `steam_activity_read`; Store-only доступ по `steam_wishlist_read` к уже доступному wishlist или публичному Store-кэшу без флагов владельца. `AchievementPage={unlocked:Fact<int>,total:Fact<int>,items:Achievement[],next_cursor}` |
| `steam_list_wishlist` | optional `on_sale` bool и `sort=added\|discount\|price\|release` default added, `limit,cursor`, optional `include_display_estimate=false` | `WishlistGame[]` и `steam_wishlist_read`. Опциональная проекция оценки в RUB. Сортировка price по исходным ценам одной валюты, пропуски в конце. `on_sale=true` не считает неизвестную цену отсутствием скидки |
| `steam_get_price_history` | `app_id,from,to` required, UTC полуинтервал `[from,to)` до 366 суток, optional `country` из доступного scope (default настроенный), `currency` ISO 4217 (default ожидаемая для текущей страны, обязательно при неоднозначном архиве), `limit,cursor` | `{country,currency,points:Price[],gaps:Interval[],retained_from:datetime\|null,minimum_observed:PriceMinimum\|null}`. Один ряд страны и валюты по возрастанию времени. `PriceMinimum={amount:Money,observed_at:datetime,from:datetime,to:datetime}` по всему запрошенному окну, при равенстве самое раннее наблюдение. Право `steam_wishlist_read`, только принадлежащие доступной проекции наблюдения |
| `steam_list_sessions` | `from,to` UTC полуинтервал до 366 суток, optional `game_key,status,limit,cursor` | `Session[]`. `steam_activity_read`, сортировка `started_at DESC`, пересечение с окном, длительность всего подтверждённого отрезка в строке. `status=running\|completed\|interrupted` |
| `steam_get_activity_stats` | `from,to` UTC полуинтервал до 366 суток, `bucket=day\|week` default week (UTC, Monday), optional `game_key` | `{scope_from,scope_to,coverage_from:datetime\|null,session_count:int,observed_seconds:int,by_bucket:Bucket[],coverage_gaps:Interval[],top_games:GameStats[]}` на текущем устройстве, `steam_activity_read`. Начатые сессии считаются по start в окне; время — пересечение подтверждённых интервалов. «0» для пустого периода допустим только при известном покрытии |
| `steam_list_news` | optional `app_id, scope=tracked\|library\|wishlist\|interests` default tracked, `type=patch\|update\|dlc\|event\|announcement`, `from,to` ограничение 366 суток при явных датах, `limit,cursor` | `NewsItem[]` по времени публикации DESC. `steam_news_read`; фильтры членства дополнительно требуют разрешения соответствующего источника. По tracked результат содержит только разрешённые области и может быть partial. Не возвращает сырое HTML |

### Записи

| Тип | Поля |
|---|---|
| `GameMetadata` | `game_key, app_id:int\|null, title:Fact<string>, genres:Fact<Tag[]>, categories:Fact<Tag[]>, cover_url:Fact<https_url>, store_url:https_url\|null, availability:Fact<paid\|free\|coming_soon\|released_unknown_price\|unavailable>`. `Tag={id:uint32,label:string}`. Допущенные cover URL публичны, локальные пути не передаются |
| `LibraryGame` | `metadata:GameMetadata, owned:Fact<bool>, installed:Fact<bool>, lifetime_minutes:Fact<int>, last_played_at:Fact<datetime>`. `last_played_at` опирается на подтверждённое поле Steam; данные локального последнего запуска — в сессиях |
| `Achievement` | `id:string, name:Fact<string>, description:Fact<string>, unlocked:Fact<bool>, unlocked_at:Fact<datetime>, hidden:Fact<bool>`. `hidden` сохраняет правила выдачи Steam. UTC unlock time либо причина отсутствия |
| `WishlistGame` | `metadata:GameMetadata, added_at:Fact<datetime>, release_state:Fact<coming_soon\|released\|early_access\|unavailable>, release_label:Fact<string>, price:Fact<Price>`. Текст даты не считается нормализованным событием релиза |
| `Session` | `session_id:UUID,game_key,device_id,state,started_at:Fact<datetime>,ended_at:Fact<datetime>,last_seen_at:datetime,observed_seconds:int,evidence_quality:confirmed\|partial,coverage_gaps:Interval[]`. `Interval={from:datetime,to:datetime}`. `Bucket={from,to,observed_seconds,session_count}`. `GameStats={game_key,observed_seconds,session_count}`, до 10. Факты по текущему устройству |
| `NewsItem` | `news_id:opaque, app_ids:uint32[], original_id:string, title:string, excerpt:string\|null, publisher:string\|null, published_at:Fact<datetime>, type, url:https_url, official_evidence:steam_announcement\|official_rss, evidence:Evidence`. Детерминированно нормализованные метаданные, ограниченные длины текста (title 300, excerpt 600) |

Пример запроса `steam_list_wishlist` для первых 10 записей со скидкой и условного ответа с отсутствием подтверждённого снимка.

```json
{
  "name": "steam_list_wishlist",
  "arguments": {"on_sale": true, "sort": "discount", "limit": 10}
}
```

```json
{
  "schema_version": 1,
  "device_id": "00000000-0000-4000-8000-000000000001",
  "account_ref": "steam-profile-demo",
  "status": "unavailable",
  "data": null,
  "sources": [{
    "source": "steam_wishlist",
    "state": "unverified",
    "observed_at": null,
    "last_attempt_at": "2026-12-14T20:46:06Z",
    "retry_at": null,
    "reason": "ambiguous_empty_response"
  }],
  "next_cursor": null
}
```

## Оценка в RUB · проекция чтения

`Price`, `PriceMinimum` и факты событий содержат исходные цены Steam. Для активного KZ-профиля валюта KZT, цены хранятся со шкалой 2. Производная оценка применяется только к свежей либо явно подписанной сохранённой цене этого же ряда, когда курс действующий. Изменение курса не влияет на `observed_at`, историю, минимум, скидку, сортировку, идентификатор или создание ценового события.

- Если разрешённый вызов `steam_list_wishlist` или `steam_get_game` явно запрашивает `include_display_estimate`, ответ дополнен `display_fx:DisplayFx`. В строке `WishlistGame` или `data` карточки есть `display_estimate:RubEstimate|null`. Без opt-in поля опускаются. `RubEstimate={amount:Money,estimated:true}`, `amount.currency="RUB",amount.scale=2`. Это текущая оценка исходной `current`, а не поле `Price`, не платёж и не ретрооценка истории.
- `DisplayFx={state,reason,quote}`, `state=available|unavailable|disabled`, `reason=null|expired|missing|invalid_quote|unsupported_pair|permission_denied|disabled`. Если state не available, `quote=null` и `display_estimate=null`. Отказ FX не меняет успешный результат чтения исходного Price. Один ответ использует одну ревизию курса для всех строк. При пагинации с оценкой курсор привязан также к ревизии курса и настройке; при изменении/истечении — `cursor_expired`.
- `FxQuote={base:"KZT",quote:"RUB",source:"nbk"|"cbr"|"manual",source_url:https_url|null,effective_date:date|null,checked_at:datetime|null,published_at:datetime|null,configured_at:datetime|null,valid_until:datetime,rate:decimal_string,adjustment_pct:decimal_string,effective_rate:decimal_string}`. `rate` и `effective_rate` — **RUB за 1 KZT**, строго положительные. Строка по десятичной записи без экспоненты, до 12 десятичных знаков. Поправка знаковая (предлагаемый предел от −50,00 до +50,00 %), для manual равна "0". В auto обязательны дата действия, проверка и ссылка, `configured_at=null`; у manual обязательны время сохранения и крайний срок, автоматические метки nullable. `published_at` у XML источников без часа остаётся null. Для UI подписывать `checked_at` как «проверено», а дату как «курс на…». Ручная ставка выдаётся только при разрешении отправки этой проекции. Конфигурация и обновление курса выполняются через локального владельца данных, MCP остаётся read-only.
- Пример на демонстрационном курсе: `current={minor:507200,currency:"KZT",scale:2}`, `rate="0.176"`, `adjustment_pct="2"`, `effective_rate="0.17952"` → `display_estimate={amount:{minor:91053,currency:"RUB",scale:2},estimated:true}`. При истечении остаётся цена 5 072 KZT и ясная причина отсутствия оценки. Данные, необходимые для alerts, берутся из `Price`; ни числа в RUB, ни FX-метаданные не входят в типизированные ценовые события. Dot при разрешённом чтении может показать оценку для бюджета, обозначив источник, дату, направление пары и приблизительность.

## События Runtime и внешний канал Dot

Регистрация в доверенном дескрипторе через `EventKind` и typed Facts. Существующий `Observation` v1 содержит `schema_version, kind, transition, subject_id, source_event_id, position, observed_at, expires_at, historical, facts` и необязательный `parent_event_id`. UTC, сериализованный объект до 4096 байт. `position` растёт для одного subject/kind в рамках изолированного Steam scope; outbox атомарен с фактом, повтор сохраняет позицию и ID. `subject_id` строится из непрозрачного account scope и ключа, где применимо — из страны/валюты или локального устройства. Внешнее событие — существующий `marvin.context.significant_event`, категория games, provider steam, приоритет normal по умолчанию, версия envelope 1. В нём только штатные метаданные, TTL, correlation, deliver/reply deadlines. Детальный payload доступен по разрешённому `dot_investigate_event`; не добавлять новый webhook или отдельную подписку. [Observation](../../../src/marvin/core/observations.py) · [Общий envelope](../../../src/marvin/core/event_schema.py)

| Kind / transition | Типизированные facts и ключ дедупликации | Маршрут / предложенный TTL |
|---|---|---|
| `steam.discount_started` / `entered` | `{app_id,country,currency,price:Price,episode_id:opaque,evidence:Evidence}`, subject = price scope игры. `source_event_id` = хеш kind, scope, episode. Новый эпизод после подтверждённого возврата к отсутствию скидки и нового входа. Снимки с неизвестностью эпизод не закрывают | Локально и при согласии Dot; 24 ч |
| `steam.price_dropped` / `point` | `{app_id,country,currency,previous:Money,current:Money,previous_observed_at,episode_id,evidence}`. Ключ = episode + stable price transition/позиция. Повтор того же наблюдения не переоткрывает эпизод. На одном снимке со стартом скидки внешняя и локальная доставки объединены при admission | Локально и при согласии Dot; 24 ч |
| `steam.wishlist_released` / `point` | `{app_id,prior_state:"coming_soon",new_state:"released",evidence}`. Ключ = scope + app + подтверждённый переход. Удаление/повторное добавление и исправление даты не переигрывают релиз | Локально и при согласии Dot; 48 ч |
| `steam.official_news_published` / `point` | `{news_id,app_ids,news_type,title,url,evidence}`. Ключ = source canonical ID + scoped audience. Cross-feed слияние только по общей подтверждённой идентичности. Редакция текста не вызывает повтор | Новостная лента; по локальным настройкам для значимых типов и Dot; 36 ч |
| `steam.session_started`, `steam.session_ended` / `point` | `{session_id,game_key,device_id,evidence_quality}`, для ended также `state,observed_seconds,ended_at:Fact<datetime>`. Ключ = device + session + переход | Локальная проекция/состояние; внешние события для каждой сессии не включаются в предложенную политику |

Ценовые и release facts требуют `steam_wishlist_read`, news — `steam_news_read`, локальные session facts — `steam_activity_read`. Scope проверяется при регистрации/приёме, выдаче расследования, доп. запросах и перед внешним эффектом. Экспирация, скрытие scope, отзыв и удаление профиля снимают pending доставки. Открытия экрана, переподключение или первое наполнение не являются значимыми событиями. Локальный маршрут владельцу независимо применяет настройки при закрытом MCP-доступе. При изменении региона истории не склеиваются и начинаются с новой базовой точки. Повтор события сохраняет корреляцию и записи доставки с проверкой фактического результата.

Сигнал к анализу может прийти из одной подтверждённой Steam-новости или скидки. Dot сопоставляет её с сессиями/библиотекой лишь при доступе к ним, вызывает `marvin_show_message` с `initiative`, привязывает причины к наблюдениям и маркирует гипотезы. Для «Находок Dot» предлагается явная типизированная запись в общей очереди Dot со ссылкой на коррелированный Rich Response. Сервер устанавливает источник на основании проверенного события. Варианты общего owner-контракта и совместимости GitHub описаны в [проекте расширения](Dot-Discoveries.md). Обработка ответа не создаёт взаимно вызывающийся Steam event. Если пользователь хочет отдельную периодическую инициативу «вернуться к игре» без события, предложенный путь — существующий Daily Briefing с разрешёнными Steam-чтениями, включение отдельно согласуется.
