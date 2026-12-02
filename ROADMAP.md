# Дорожная карта Marvin v1

Общий трекер: [Marvin v1.0 — #1](https://github.com/Troyevv/Marvin/issues/1). Нормативная база: [ТЗ](docs/SPEC_V1.md), [EDGPT](docs/EDGPT_DATA.md), [Windows/Desktop](docs/WINDOWS_DESKTOP.md), [приёмка](docs/ACCEPTANCE.md).

**14 рабочих задач, четыре этапа. R1.1 и R1.2 ожидают совместной сквозной приёмки на ПК владельца.** Номер R обозначает устойчивый идентификатор работы, а номер GitHub — конкретную issue. Не переиспользовать один R-номер для другой механики.

## Этапы

| Этап | Содержание | Итог |
|---|---|---|
| R1 | MCP, ядро, операции и UI | Проверенное подключение и работающая основа приложения |
| R2 | EDGPT и SQLite | Независимый сбор, полезное состояние игры и история |
| R3 | Windows | Диагностика и управляемое обслуживание компьютера |
| R4 | Desktop и выпуск | Адресное управление интерфейсом и устанавливаемая v1 |

## Задачи и зависимости

Зависимости ниже — условия завершения интеграции задачи. Они не запрещают разработку независимых контрактов/fixtures заранее. R1.1 проверяет image/write/overlay в самом начале; R4.1–R4.2 доводят наблюдение и управление до полноценного продукта.

| Задача | Результат | Зависимости | Статус |
|---|---|---|---|
| [R1.1 · #2](https://github.com/Troyevv/Marvin/issues/2) | Аудит EDGPT и сквозной MCP probe | — | Локальный probe проверен; ChatGPT/Windows — совместная проверка с R1.2. [Отчёт](docs/integration/R1.1-results.md) |
| [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) | Runtime, модули, задачи, IPC, SQLite и start_dev.bat | [R1.1](https://github.com/Troyevv/Marvin/issues/2) | Реализовано в исходниках. [Запуск и приёмка на ПК](docs/integration/R1.2.md) |
| [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) | Gateway, разрешения, операции и helper | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Запланировано |
| [R1.4 · #5](https://github.com/Troyevv/Marvin/issues/5) | Overlay, трей и центр управления | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) | Сбор, исторический импорт и raw-хранилище | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Запланировано |
| [R2.2 · #7](https://github.com/Troyevv/Marvin/issues/7) | Игровое состояние, проекции и история | [R2.1](https://github.com/Troyevv/Marvin/issues/6) | Запланировано |
| [R2.3 · #8](https://github.com/Troyevv/Marvin/issues/8) | MCP-запросы, сравнения, аналитика и личный справочник командира | [R2.2](https://github.com/Troyevv/Marvin/issues/7), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R3.1 · #9](https://github.com/Troyevv/Marvin/issues/9) | Системная диагностика и провайдеры | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R3.2 · #10](https://github.com/Troyevv/Marvin/issues/10) | Диски, файлы и управляемая очистка | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R3.3 · #11](https://github.com/Troyevv/Marvin/issues/11) | Автозагрузка, службы, задачи и настройки | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R3.4 · #12](https://github.com/Troyevv/Marvin/issues/12) | Процессы и приложения | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R4.1 · #13](https://github.com/Troyevv/Marvin/issues/13) | Окна, снимки, UIA и координаты | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R4.2 · #14](https://github.com/Troyevv/Marvin/issues/14) | Ввод, управление и экстренная остановка | [R4.1](https://github.com/Troyevv/Marvin/issues/13), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) | Стабилизация, приёмка и Windows-релиз (Marvin.exe) | Все предыдущие задачи | Запланировано |

Каждая issue содержит цель, объём, критерии приёмки и ссылки на профильные требования. Допустимо несколько связных PR для одной крупной задачи; issue закрывается после всей приёмки, а не после первого каркаса.

В R1.2 реализованы сохранение маршрута Secure MCP Tunnel (напрямую, HTTP или SOCKS5), запуск через общий bootstrap и диагностику прокси и туннеля. Проверить через BAT по A04; в R4.3 повторить через EXE по A35. [Сценарии приёмки](docs/ACCEPTANCE.md#проверка-прокси-secure-mcp-tunnel--a04--a35)

## Порядок работы

1. Начать с [R1.1 — #2](https://github.com/Troyevv/Marvin/issues/2): получить исходник EDGPT и проверить реальный путь ChatGPT → Marvin. Если исходник недоступен, назвать точный отсутствующий вход, не сочинять старую реализацию.
2. Независимый каркас R1.2 можно разрабатывать параллельно аудиту. После его завершения подключить общий gateway/operations из R1.3 и закончить интерфейс R1.4.
3. После общей основы EDGPT, диагностика Windows и наблюдение Desktop могут разрабатываться параллельно. Номер этапа R4 не заставляет откладывать проверку скриншотов до конца R3.
4. Очистка, автозагрузка и прочие изменения требуют рабочего подтверждения и общего исполнителя. Desktop-ввод требует готовых наблюдений и локального управления сессией.
5. R4.3 объединяет все направления и выпускает приложение после реальной Windows/MCP-приёмки.

Не заменять этот план неопределённым «сначала урезанный MVP». Внутренние итерации допустимы, согласованные функции v1 остаются в задачах.

## Трассировка требований

| Требование из ТЗ | Основные задачи |
|---|---|
| MCP-01 | [R1.1 · #2](https://github.com/Troyevv/Marvin/issues/2), [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) |
| CORE-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) |
| JOB-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) |
| STORE-01 | [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3), [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6), [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) |
| OPS-01 | [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) |
| UI-01 | [R1.4 · #5](https://github.com/Troyevv/Marvin/issues/5) |
| ED-01 | [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) |
| ED-02 | [R2.2 · #7](https://github.com/Troyevv/Marvin/issues/7) |
| ED-03 | [R2.3 · #8](https://github.com/Troyevv/Marvin/issues/8) |
| SYS-01 | [R3.1 · #9](https://github.com/Troyevv/Marvin/issues/9) |
| SYS-02 | [R3.2 · #10](https://github.com/Troyevv/Marvin/issues/10) |
| SYS-03 | [R3.3 · #11](https://github.com/Troyevv/Marvin/issues/11) |
| SYS-04 | [R3.4 · #12](https://github.com/Troyevv/Marvin/issues/12) |
| DESK-01 | [R4.1 · #13](https://github.com/Troyevv/Marvin/issues/13) |
| DESK-02 | [R4.2 · #14](https://github.com/Troyevv/Marvin/issues/14) |
| REL-01 | [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) |

Матрица A01–A37 (включая оба способа запуска в A04/A35) в [ACCEPTANCE.md](docs/ACCEPTANCE.md) связывает результат с проверкой. До фактического испытания пункты не считаются выполненными. Ограничение исходных данных игры отличается от отсутствия реализации обработчика.

## Входные условия

Для R1.1 установлен [источник EDGPT](docs/integration/EDGPT.md). Остался вход для приёмки на Windows — целевой workspace ChatGPT, отдельный Secure MCP Tunnel и проверка одноразовых локальных решений. [Проверка на ПК](docs/integration/R1.1.md).

Для платформенной приёмки потребуется Windows-стенд и доступ к целевому MCP-подключению. Отсутствие такой среды не мешает работе с fixtures, но не позволяет объявить нативный сценарий проверенным.

## Стартовый запрос для Codex

> Прочитай AGENTS.md, docs/SPEC_V1.md, docs/DECISIONS.md, docs/ACCEPTANCE.md и ROADMAP.md. Возьми issue #2 (R1.1). Установи точный источник и механизм подключения EDGPT, затем реализуй минимальную сквозную проверку JSON, изображения, безопасного действия и сообщения в локальное окно через целевой ChatGPT. Рабочее подключение EDGPT сохрани до приёмки. Не добавляй функции вне v1. Если исходники или целевая среда недоступны, подготовь независимые контракты и воспроизводимый harness, укажи конкретный блокирующий вход и не заявляй перенос завершённым. Оформи результат отдельным PR с выполненными проверками и ограничениями.
