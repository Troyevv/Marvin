# Spansh и EDExo · каналы связи, разрешения и черновики

**Черновики от 12–13.12.2026. По отдельному запросу о фотографиях [получен ответ Bahuckel](#edexo-198).**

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

## X2 · игровые фотографии

Повторная проверка 13.12.2026. [Матрица 117 видов](X2-PHOTOS.md) и [поставляемые титры](../../../../src/marvin/edgpt/edexo/PHOTOS.md). Встроены только исходные кадры Galactic Exploration Catalog. Переход на Canonn из сканера удалён. Источники ниже проверялись при разработке. Приложение их не опрашивает.

### Frontier и автор кадра

Сопоставлены тексты [Elite Dangerous Media Usage Rules, Will Flanagan, Frontier, 03.05.2019](https://forums.frontier.co.uk/threads/elite-dangerous-media-usage-rules.510879/) и [Frontier Support, 26.07.2021](https://customersupport.frontier.co.uk/hc/en-us/articles/4404292442642-How-can-I-use-Elite-Dangerous-media). Форум ответил 403, поддержка перенаправила на вход. Удалось получить и прочитать оба оригинала в архиве Common Crawl. Из каждой записи извлечено тело ответа HTTP, сверена контрольная сумма SHA-1 в Base32. Для повторения взять поле filename из индекса на data.commoncrawl.org, запросить указанный диапазон байтов включительно и распаковать gzip.

| Документ | Срез UTC и индекс WARC | Диапазон | Digest |
|---|---|---|---|
| Пост №7773248 | [18.08.2019, 22:13:26](https://index.commoncrawl.org/CC-MAIN-2019-35-index?url=forums.frontier.co.uk/threads/elite-dangerous-media-usage-rules.510879*&output=json) | 475517108–475541956 | OBCYU7KVX3KLB7OOWWPTHLJTRW6OI5QO |
| Статья №4404292442642 | [23.06.2025, 18:06:41](https://index.commoncrawl.org/CC-MAIN-2025-26-index?url=customersupport.frontier.co.uk/hc/en-us/articles/4404292442642*&output=json) | 138512886–138523411 | NKEUCIMMT3XKUUR7TGIS6GF7RSGMI5EK |

У [Wayback](https://archive.org/wayback/available?url=forums.frontier.co.uk/threads/elite-dangerous-media-usage-rules.510879/) есть указатель на 20.04.2026. Текст этой копии прочесть не удалось. Более позднюю редакцию или персональное разрешение Frontier не подтверждаю. Вывод ограничен проверенными публикациями и бесплатным некоммерческим использованием.

- **Who is this for?** В обеих публикациях перечень открыт, «can include, but is not exclusive to». Бесплатный фанатский справочник подходит по назначению. Для иных форматов предложено уточнение у community team.
- **Asset Usage** запрещает вводить в заблуждение и выдавать себя за Frontier. Для рекламы и коммерческих проектов нужно предварительное разрешение. Повторные пользователи также соблюдают правила. Frontier оставляет право отзыва при искажении или ущербе бренду. Бесплатный репозиторий и тестовая сборка сохраняют ограничения на кадры. Перед коммерческим применением их требуется удалить или получить новые права.
- **Attributing Content to Frontier** требует легко доступной атрибуции Frontier Developments plc. Краткая форма находится в подсказке изображения, полная в PHOTOS.md, вместе с ссылкой на игру. Тот же подход применяют [Elite Dangerous Almanac](https://github.com/Elite-Dangerous-Almanac/Almanac-Core/blob/4bf16d259662847c8857498ed17b9d27a2d67997/LICENSE) и [Field Manual](https://edfieldmanual.com/wiki/Elite_Dangerous_Field_Manual:Legal_and_Trademark_Notice). Это примеры практики.
- [EULA §§2.1, 3, 7.3.4–5](https://store.steampowered.com/eula/359320_eula_0) регулирует игру и права на пользовательские публикации. Права Frontier на игровую графику не дают Marvin общего разрешения распространять композицию чужого кадра.

### Право на выбранные снимки

[Правила GEC](https://edastro.com/gec/rules) запрещают нарушать авторские права, требуют указывать заимствования и исключают материалы с ограничениями на копирование. Под галереями, например [Black Sage Fields](https://edastro.com/gec/view/74), стоит отдельное «All content is licensed under Creative Commons (CC BY-NC-SA 3.0)». Сохраняется копирайт CMDR Orvidius. [Лицензия](https://creativecommons.org/licenses/by-nc-sa/3.0/legalcode.en) §3 допускает копирование, включение в коллекцию, распространение и показ. §4(a–d) требует указать лицензию, сохранить атрибуцию и некоммерческое назначение, производные материалы распространять на совместимых условиях. §5 исключает гарантию прав на чужие работы. Основание для использования вклада авторов — публичное заявление на страницах публикаций. Это не индивидуальные договоры с каждым автором.

По [индексу GEC](https://edastro.com/gec/json/all) из 664 объектов отобраны 116 по биологии и ещё 15 по именам родов. Проверены подписи галерей и вставок в статьях, просмотрены 76 кандидатов. Учитывались загрузивший участник или автор оригинальной публикации, текст о теле и конкретном виде, форма и отсутствие указания на заимствование. Не включались перепечатки с явным другим источником, сомнительные соответствия и кадры, где организм неразличим. Например, подписи Indigo Bacterium недостаточно. В GEC 74 опечатка Cotexum сохранена в титрах, вид Cortexum подтверждается названием окраски Sage и разветвлённой формой по [сравнительным снимкам](https://ed-dsn.net/en/cactoida_en/). Для GEC 729 единственный указанный Clypeus — lacrimam, также проверена [форма щита](https://ed-dsn.net/en/clypeus_en/). Для GEC 201 цвет Pluma следует из описания системы. Цвет не выводился из освещения кадра. При противоречии или отзыве убрать запись и соответствующий файл, пересобрать пакет и обновить иллюстрации и матрицу.

### EDEXO 198

14.12.2026 получен письменный ответ FeraL (CMDR Falrenica, Bahuckel) на запрос об офлайн-хранении, показе, уменьшении, включении в GitHub и бесплатных Windows-сборках Marvin. Под каждым снимком сохраняются имя фотографа, EDEXO, [Bahuckel](https://bahuckel.com/) и © Frontier Developments plc.

**Согласование завершено 14.12.2026.** FeraL одобрил [подпись и отдельную благодарность в темах MARVIN и COVAS](X2.md#согласованная-подпись-edexo). Владелец Marvin принял оформление. Условие выпуска о согласовании с Bahuckel выполнено.

Разрешение охватывает собственные фотографии CMDR Falrenica из переданного архива, а также его нынешние и будущие снимки в [репозитории EDEXO](https://github.com/bahuckel/EDEXO). Для новых кадров сверяем автора, вид и окраску, сохраняем ссылку на исходную ревизию и контрольные суммы в действующем каталоге. **Фотографии ED-DSN исключены до получения отдельного разрешения**, в том числе при наличии файла в репозитории EDEXO.

Bahuckel предложил бесплатно разместить информацию о Marvin в разделе инструментов на своём сайте. Владелец Marvin согласился. Факт публикации пока не подтверждён. Переписка и частная ссылка на архив не публикуются.

В [лицензии EDEXO](../../../../src/marvin/edgpt/edexo/LICENSE) вклад участника разрешён самому EDEXO. Подтверждения передачи права разрешать распространение в другом приложении нет. Для снимков других фотографов из архива отдельных разрешений нет.

| Папка автора | Снимков | Решение |
|---|---:|---|
| CMDR Falrenica | 157 | Включены по разрешению фотографа |
| CMDR PhoEniXDFA | 7 | Ожидают согласия |
| The Stellar Exobiologists Guild без имени | 5 | Уточнить авторство и право на распространение |
| CMDR Nimblor [TSEG] внутри папки гильдии | 28 | Ожидают согласия |
| ED-DSN | 0 | Не заимствовать из репозитория EDEXO |

**Проверка архива.** Оригинал из ответа автора — Images.rar, SHA-256 `5d03bbd78eb23356edfa69422ff5ba271ea848d4410f4f8088949a61ee492cd3`. Извлечены 197 разных изображений, desktop.ini пропущен. Сопоставление по полному названию внутри существующих 117 видов, с просмотром кадров. Окраска взята из подписи фотографа. Для 151 цветного кадра Falrenica проверены 150 уникальных пар вид–цвет по [английским именам Journal и EDSM](https://github.com/bahuckel/EDEXO/blob/fbea377e2dee6216cfdd5cab7ef68bea5b2eaa69/data/codex/game-english-names.json) и префиксу токена вида. Два ракурса Fungoida bullarum Gold сохранены. У шести кадров нет отдельного цветового варианта. Освещение не служит доказательством цвета. Игровые журналы фотографов не предоставлены.

Для сверки использованы [реестр авторов](https://github.com/bahuckel/EDEXO/blob/fbea377e2dee6216cfdd5cab7ef68bea5b2eaa69/data/species/photo-credits.json) и 196 полноразмерных JPG той же ревизии. Среднее абсолютное расхождение RGB при приведении к 64 × 32 меньше 1 из 255 для 180 пар с различными файлами EDEXO. В том числе подтверждены 152 кадра Falrenica. Совпадений с изображениями без указанного автора нет. Из архива напрямую добавлены также пять кадров Falrenica без пары в этой ревизии, проверенных по папке, подписи и внешнему виду — Prasinum Bioluminescent Anemone, Bacterium alcyoneum Lime, Electricae radialem Cyan, Osseus spiralis Turquoise и Tussock pennatis Yellow. Одноимённые файлы в других папках не использованы. В поставку не копировались фотографии из публичного репозитория EDEXO.

| Имя в архиве | Результат сверки |
|---|---|
| Luteolum Anemone - Rubeum Bioluminescent Anemone | Совпадает с Rubeum-Bioluminescent-Anemone.jpg. Не назначать Luteolum |
| Roseum Sinuous Tubers - Prasinum Sinuous Tubers | Совпадает с Sinuous-Tubers-Prasinum.jpg. Roseum у PhoEniXDFA отложен |
| Anemone Roseum Bioluminescent Anemone, включая второй ракурс | Roseum Bioluminescent Anemone, отдельно от Roseum Anemone |
| Conchha Renibus - Aquamarine | Concha renibus, совпадает с кадром Nimblor. Отложен |
| Bacterium Cerbrus- Green, Concha Labiata- Grey и Teal | Исправлено только разделение имени и цвета |

### Остальные источники и пробелы на 13.12.2026

Проверка 13.12.2026. У [EDEXO](../../../../src/marvin/edgpt/edexo/LICENSE) разделы SCOPE и THE PHOTOGRAPHS исключают снимки из лицензий на данные и код. В [NOTICE, Species photographs](../../../../src/marvin/edgpt/edexo/NOTICE.md#species-photographs) перечислены 179 снимков авторов для EDEXO и 17 снимков ED-DSN. Договорённость владельца сети с EDEXO не распространяется на Marvin.

У Canonn [статья Fonticulua](https://canonn.science/codex/fonticulua/) и [исходные материалы](https://github.com/canonn-science/canonn.science/tree/a9ac300de441880629e2bc480f8eb70a8e644216/content/articles/fonticulua) позволяют сверять вид, цвет и подписи. В [форме Codex Samples](https://docs.google.com/forms/d/e/1FAIpQLSdtS-78k6MDb_L2RodLnVGoB3r2958SA5ARnufAEZxLeoRbhA/viewform) указано «include them in our tools». Подтверждения права на передачу снимков стороннему приложению не найдено. Лицензии на код Bioforge, EDMC-Canonn и логотипы CanonnMedia такого права не подтверждают. У SrvSurvey ссылки на общую коллекцию. Повторное использование клиентом не доказывает права на оригинал. Прямой доступ к сайту Canonn из проверяющей среды завершился таймаутом. Для путей статей использован репозиторий Canonn.

У [Canonn Codex](https://us-central1-canonn-api-236217.cloudfunctions.net/query/codex/ref) 794 записи с автором и адресом для 114 видов. Проверенный пример 2310101 имеет cacheControl public, max-age=31536000, immutable. Это параметр HTTP, он не передаёт авторских прав. Из 89 пробелов Canonn потенциально закрывает 86. В EDEXO есть JPG для 101 вида, из которых 74 отсутствуют в поставке. Для Sinuous Tubers Roseum в EDEXO указано авторство PhoEniXDFA. Для Violaceum и Viride нет указателя на кадр в обоих наборах. [ED-DSN](https://ed-dsn.net/en/sinuous-tubers_en/) показывает четыре другие разновидности. У [ED-DSN](https://ed-dsn.net/en/exobiological-flora/) есть авторы и страницы всех 21 родов, общей лицензии на фотографии не найдено.

В [ED.Assistant](https://github.com/IgorBabayan/ed-assistant/tree/098fcd6c9/ED.Assistant/Assets/Biology) найдено 116 WebP. Лицензия программы не доказывает происхождение файлов. При проверке Fonticulua/1801.webp и [Segmentatus Emerald](https://ed-dsn.net/wp-content/uploads/2021/06/Fonticula-segmentatus-Emerald-1024x576.png) совпадают композиция и объекты, корреляция NCC 0,997742 при приведении к 256 × 144. Нужна цепочка прав. [Индексы Tuber](https://github.com/IgorBabayan/ed-assistant/blob/master/ED.Assistant/Data/Biology/Genus.cs) 2606 и 2607 дают два адресных запроса для недостающих видов. [Field Manual](https://edfieldmanual.com/wiki/Elite_Dangerous_Field_Manual:Image_Use_Policy) исключает фотографии из лицензии текста. Поиск изображений Wikimedia Commons по Elite Dangerous exobiology и Sinuous Tubers не дал результатов. Доступность файла в публичной галерее сама по себе не учитывалась как разрешение.

**Как закрывать пробелы**. В приоритете единый запрос Canonn, параллельно EDEXO и владельцам двух кадров через ED.Assistant. При отказе на распространение, но разрешении частного офлайн-использования, отдельно согласовать режим получения одного разрешённого комплекта без включения в Git. Альтернатива для последних пробелов — адресная просьба авторам реальных снимков с токеном Codex и согласованной подписью. Ни один запрос ниже не отправлен.

### Единый запрос Canonn на английском языке · черновик, не отправлен

**Subject — Permission for credited offline use of Canonn’s Elite Dangerous surface biology photographs in Marvin**

Hello Canonn Research Group,

I maintain Marvin, a personal, non-commercial desktop assistant for Elite Dangerous. I would like to help players recognise organisms on the surface using real in-game photographs. May I use the rights-cleared part of your Codex Samples surface biology collection in Marvin’s EDGPT field guide?

Could you confirm which contributors have authorised this reuse, whether you can grant it on their behalf, and which files or authors must be excluded? I would appreciate a single approved manifest or export with stable identifiers, genus, species, exact variant where known, image URL, photographer credit, original source link and applicable terms. Please also indicate any required Frontier acknowledgement or permissions that I must obtain separately.

I would like to keep a local offline copy and create resized previews. Please specify separately whether the permission covers private use, storage in the project repository, and packaging in non-commercial test builds or releases. If bundling is excluded, would a user-initiated download for local use be permitted, and under what caching and rate limits?

The guide would display the photographer’s chosen credit and link to Canonn and the original source. I will honour exclusions, corrections and removal requests. I do not intend to sell the images, use them to train models or present Marvin as an official Canonn or Frontier product.

Thank you for your time and for documenting these discoveries.

### Дополнительные черновики для согласования

**Frontier Community Team · уточнение применимости правил**

Hello Frontier Community Team,

I maintain Marvin, a free, non-commercial, unofficial desktop companion for Elite Dangerous. Could you confirm that the published Media Usage Rules still apply to showing credited in-game screenshots inside a field guide, including offline copies distributed in a public Git repository, free Windows builds and screenshots of that interface? We will preserve the long-form attribution, avoid advertising or endorsement, obtain permission for the photographers’ contributions separately and honour removal requests. Please let us know if different terms now apply.

**EDEXO · для Bahuckel и участников**

Hello CMDR FALrenica,

May we use your own contributed species photographs in Marvin, a free non-commercial Elite Dangerous companion? Would you also forward this request to PhoEniXDFA, Nimblor and the Stellar Exobiologists Guild for their own contributions, particularly Sinuous Tubers Roseum? We understand EDEXO cannot sublicense contributions. Please identify approved files in photo-credits.json, any exclusions, preferred credits and any corrections to species or colours. Could each rights holder separately confirm private offline use, local resizing, public Git inclusion, free Windows builds and screenshots of the field guide? We will retain the original attribution, acknowledge Frontier, respect withdrawal and exclude ED-DSN material without separate permission.

**ED-DSN · для координаторов обзора Artemis**

Hello ED-DSN team,

Could you identify a subset of your exobiological flora photographs that you are authorised to share with Marvin, a free non-commercial companion? Please forward this request where appropriate. We would like to credit the network and photographers as requested. Please list the approved originals, species, confirmed variants and any limits on offline storage, resizing, public source distribution, free Windows builds and screenshots of the guide. We will not assume that another project’s permission extends to Marvin. Any lead on original photographs of Violaceum or Viride Sinuous Tubers would be particularly helpful.

**ED.Assistant · два конкретных кадра**

Hello ED.Assistant maintainers,

Could you identify the original photographers and sources for ED.Assistant/Assets/Biology/Tuber/2606.webp and 2607.webp, and confirm the species with original Codex evidence? Would you please forward this request to the capture authors? Marvin is an unofficial free non-commercial Elite Dangerous field guide. May we display the originals locally offline, resize them, include them in the public repository and free Windows builds, and show screenshots of the interface? Please specify permissions separately, along with preferred attribution, source links and exclusions. We will honour correction or removal requests and credit Frontier independently.
