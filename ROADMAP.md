# Дорожная карта Marvin v1

Общий трекер: [Marvin v1.0 — #1](https://github.com/Troyevv/Marvin/issues/1). Нормативная база: [ТЗ](docs/SPEC_V1.md), [EDGPT](docs/EDGPT_DATA.md), [Windows/Desktop](docs/WINDOWS_DESKTOP.md), [приёмка](docs/ACCEPTANCE.md).

**В общем трекере зафиксированы 17 обязательных задач v1. Совместная проверка R1.1 и R1.2 на ПК владельца выполнена частично.** Номер R обозначает устойчивый идентификатор работы, а номер GitHub — конкретную issue. Не переиспользовать один R-номер для другой механики.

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
| [R1.1 · #2](https://github.com/Troyevv/Marvin/issues/2) | Аудит EDGPT и сквозной MCP probe | — | Запись и доставка текста подтверждены в ChatGPT. PNG прочитан в Codex. Оба варианта PNG проверены в обычном ChatGPT, пиксели модели недоступны. A02 открыт. [Отчёт](docs/integration/R1.1-results.md) |
| [R1.2 · #3](https://github.com/Troyevv/Marvin/issues/3) | Runtime, модули, задачи, IPC, SQLite и start_dev.bat | [R1.1](https://github.com/Troyevv/Marvin/issues/2) | На ПК подтверждены BAT, Amnezia HTTP, задача и сохранение после перезапуска. [Запуск и приёмка на ПК](docs/integration/R1.2.md) |
| [R1.3 · #4](https://github.com/Troyevv/Marvin/issues/4) | Gateway, разрешения, операции и helper | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Gateway, автоматическая подготовка исполнителя и локальное подтверждение всего плана реализованы. На ПК владельца проверены согласие, отказ, несколько шагов, повышение и откат. Отказ UAC и получение пикселей в ChatGPT остаются открытыми. [Протокол](docs/integration/R1.3.md) |
| [R1.4 · #5](https://github.com/Troyevv/Marvin/issues/5) | Overlay, трей, обзор, каталог модулей и оформление согласия, прогресса и истории по утверждённому макету | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Владелец принял реализованные функции и визуальные решения 03.12.2026. [Проверки](docs/integration/R1.4.md) |
| [R1.5 · #25](https://github.com/Troyevv/Marvin/issues/25) | Делегирование Codex и адаптер одиночного кадра | R1.2, R1.3, R1.4 | Основная функциональность принята владельцем на Windows в сборке R1.5. [Протокол](docs/integration/R1.5.md) |
| [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) | Сбор, исторический импорт и raw-хранилище | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3) | Реализовано, проверено на синтетических журналах. [Приёмка владельцем](docs/integration/R2.1.md) |
| [R2.2 · #7](https://github.com/Troyevv/Marvin/issues/7) | Игровое состояние, проекции и история | [R2.1](https://github.com/Troyevv/Marvin/issues/6) | Запланировано |
| [R2.3 · #8](https://github.com/Troyevv/Marvin/issues/8) | MCP-запросы, сравнения, аналитика и личный справочник командира | [R2.2](https://github.com/Troyevv/Marvin/issues/7), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R3.1 · #9](https://github.com/Troyevv/Marvin/issues/9) | Системная диагностика и провайдеры | [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R3.2 · #10](https://github.com/Troyevv/Marvin/issues/10) | Диски, файлы и управляемая очистка | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R3.3 · #11](https://github.com/Troyevv/Marvin/issues/11) | Автозагрузка, службы, задачи и настройки | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R3.4 · #12](https://github.com/Troyevv/Marvin/issues/12) | Процессы и приложения | [R3.1](https://github.com/Troyevv/Marvin/issues/9), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R4.1 · #13](https://github.com/Troyevv/Marvin/issues/13) | Окна, снимки, UIA и координаты | [R1.1](https://github.com/Troyevv/Marvin/issues/2), [R1.2](https://github.com/Troyevv/Marvin/issues/3), [R1.3](https://github.com/Troyevv/Marvin/issues/4) | Запланировано |
| [R4.2 · #14](https://github.com/Troyevv/Marvin/issues/14) | Ввод, управление и экстренная остановка | [R4.1](https://github.com/Troyevv/Marvin/issues/13), [R1.3](https://github.com/Troyevv/Marvin/issues/4), [R1.4](https://github.com/Troyevv/Marvin/issues/5) | Запланировано |
| [R4.3 · #15](https://github.com/Troyevv/Marvin/issues/15) | Стабилизация, приёмка и Windows-релиз (Marvin.exe) | Все предыдущие задачи | Запланировано |

К исходным задачам выпуска в трекере добавлены [R1.5 · Codex](https://github.com/Troyevv/Marvin/issues/25), [R1.7 · захват Windows](https://github.com/Troyevv/Marvin/issues/33) и [R4.4 · визуальное управление](https://github.com/Troyevv/Marvin/issues/28). При внешних ограничениях платформы выпуск v1 может состояться до завершения [R1.6 · Dot и Daily Briefing](https://github.com/Troyevv/Marvin/issues/29). Актуальный порядок и зависимости согласованы в [трекере проекта](https://github.com/Troyevv/Marvin/issues/1).

Каждая issue содержит цель, объём, критерии приёмки и ссылки на профильные требования. Допустимо несколько связных PR для одной крупной задачи; issue закрывается после всей приёмки, а не после первого каркаса.


В рамках R1.4 владелец подтвердил доставку семи ревизий ответа через MCP и завершил ручную приёмку. [Протокол и записи Windows](design-qa.md) · [PR #27](https://github.com/Troyevv/Marvin/pull/27).

В R1.2 реализованы сохранение маршрута Secure MCP Tunnel (напрямую, HTTP или SOCKS5), запуск через общий bootstrap, профильный запуск EDGPT с клиентами 0.0.13 и 0.0.21, проверенная резервная загрузка и диагностика подключения. На ПК остаются direct, SOCKS5 и обрыв действующего прокси по A04. В R4.3 сценарии повторяются через EXE по A35. [Сценарии приёмки](docs/ACCEPTANCE.md#проверка-прокси-secure-mcp-tunnel--a04--a35)

В ветке R1.6 реализованы локальный журнал, правила, брифинги, read-only probe и отдельные событийные подписки для вопросов и автоматического запроса брифинга. Владелец подтвердил публикацию брифинга и сквозной текстовый запрос на Windows. Для новой автоматизации открыта проверка регистрации события marvin.briefing.requested в Dot. [Настройка и сценарии](docs/integration/R1.6.md)

## Порядок работы

1. Аудит исходников EDGPT завершён. Связь через BAT и HTTP-прокси подтверждена. Остались визуальная приёмка в обычном ChatGPT и дополнительные сетевые сценарии. [Чек-лист на Windows](docs/integration/R1.2.md#совместная-приёмка-r11-и-r12-на-пк)
2. Зафиксировать результаты чтения, записи, снимка, сообщения и трёх сетевых маршрутов в задачах #2 и #3. Gateway и операции реализованы в R1.3. Владелец принял нативный интерфейс R1.4 с профилями MARVIN и COVAS. В панели доступны постоянные и сеансовые правила доступа.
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
| ED-01 | [R1.5 · #25](https://github.com/Troyevv/Marvin/issues/25) | Делегирование Codex и адаптер одиночного кадра | R1.2, R1.3, R1.4 | Основная функциональность принята владельцем на Windows в сборке R1.5. [Протокол](docs/integration/R1.5.md) |
| [R2.1 · #6](https://github.com/Troyevv/Marvin/issues/6) |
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

Для R1.1 установлен [источник EDGPT](docs/integration/EDGPT.md). Владелец подключил Marvin к своему workspace через отдельный Secure MCP Tunnel. [Проверка на ПК](docs/integration/R1.1.md).

Для платформенной приёмки потребуется Windows-стенд и доступ к целевому MCP-подключению. Отсутствие такой среды не мешает работе с fixtures, но не позволяет объявить нативный сценарий проверенным.

## Текущая контрольная точка

Результаты совместной проверки на ПК и открытые сценарии записаны в [отчёте R1.1](docs/integration/R1.1-results.md) и [протоколе R1.2](docs/integration/R1.2.md). В Windows CI прошли 17 тестов, включая BAT, native IPC, DPAPI и реальный tunnel-client. В Ubuntu CI прошли 15 применимых тестов. [Отчёт CI](https://github.com/Troyevv/Marvin/actions/runs/46853219265)

R1.8 (#45) объединяет контракт модулей и безопасное чтение профилей. Это обязательная зависимость выпуска #15. Приёмка включает интеграцию #39–42 и совместный запуск на Windows.

Ветка R1.7 реализует [одиночный Desktop Capture](docs/integration/R1.7.md). До ручной приёмки задача #33 открыта. #13 расширяет тот же сервис, #15 проверяет его в поставке.
