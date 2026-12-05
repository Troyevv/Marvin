# EDGPT в полёте · COVAS Command

Исходный проект #110 утверждён: визуальная концепция COVAS, дизайн-система v1.0 и все семь разделов Command сохраняются. Утверждённая навигация объединяет карту, этапы маршрута и прогноз топлива. По последующему заданию владельца документация дополнена согласованными направлениями компактных HUD, общими планами и Dot. Продуктовая реализация и слияние ожидают отдельных решений владельца.

**[Компактные HUD: итоговая спецификация дополнения](compact-hud/README.md)** · [единое состояние и P0–P4](compact-hud/state-and-arbitration.md) · [планы и Dot](compact-hud/plans-dot.md) · [фазы, приёмка и открытые вопросы](compact-hud/acceptance-plan.md).

**[Интерактивный Command](command/COVAS-Command.html)** · [Сценарий проверки навигации и все разделы](command/README.md) · [Ранее согласованный исходник навигации v1.0](command/approved/prototypes/COVAS-Navigation-v1.0.html).

![Выбрана Sol. Остаток на подходе, требуемый запас и ближайший прыжок видны одновременно](command/frames/navigation-sol.webp)

| Для ревью | Материал |
|---|---|
| Шесть семейств компактного HUD, ведущий факт, Command, неизвестность и поправки к изображениям | [Матрица дополнения](compact-hud/README.md) |
| Факт в игре, raw, проекция, действующий UI и недостающая работа | [Контракт данных](compact-hud/data-contract.md) |
| Художественный эталон, боковой прибор, два предпочтительных варианта Command и оригиналы передачи | [Пакет и происхождение](command/README.md#какие-материалы-использовать) |
| Компоненты, модели Qt, единая ревизия HUD и Command, правила ввода и профили | [Дизайн-система и архитектура](command/system.md) |
| Добавочная польза, доступность данных, приоритет и условия снятия | [Разделы Command](command/sections.md) · [матрица всех S01–S100](scenarios.md) |
| Реальные источники, интервалы топлива/SCO, остановки, станция и экзобиология | [Производные показатели](estimates.md) · [аудит поверхностей](architecture.md) |
| Снимок миссий на входе и разрыв EDGPT → Dot | [Воспроизведение #105 и пути значимого события](startup.md) |
| Очерёдность, кадры Chromium, приёмка двух профилей и реальные измерения | [План Command](command/verification.md) · [общая матрица проверок](acceptance.md) |

Для компактного HUD текст [дополнения](compact-hud/approved/COVAS-Codex-Supplement.md) имеет приоритет над прежними кадрами, синтетическими числами и широкими композициями. Принятый Command и оригиналы v1.0 сохранены побайтно; новый полный HTML-прототип не создаётся. Предыдущие редакции сохраняют диагностическую и историческую ценность. Концепция MARVIN имеет собственный статус и отдельную приёмку. [Материалы второй редакции по зафиксированному коммиту](https://github.com/Troyevv/Marvin/blob/1b60f55f56c768dae55071c70e6286ab9a09baf6/docs/design/edgpt-flight/README.md)

## Происхождение изображений

Кабина спокойного полёта — иллюстрация на странице PDF 39 [руководства Frontier](https://hosting.zaonce.net/elite/website/assets/ELITE-DANGEROUS-GAME-MANUAL.pdf), 1453×915 без растяжения. Кадры [подхода к VO Dock](https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/359320/ss_4e5dd596e31a5342497f873068d4d0bd48349548.1920x1080.jpg) и [боя](https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/359320/ss_ae44ddd3966a26c5f5f431472eff949eaef329cd.1920x1080.jpg) — скриншоты Frontier из [официальной галереи игры](https://store.steampowered.com/app/359320/Elite_Dangerous/), 1920×1080. Elite Dangerous и игровая графика © Frontier Developments plc. Все права на игровые материалы принадлежат правообладателям. Композиции служат только для обсуждения интерфейса, не входят в поставку Marvin. У проекта нет аффилиации с Frontier. [Правила использования игровых материалов](https://customersupport.frontier.co.uk/hc/en-us/articles/4404292442642-How-can-I-use-Elite-Dangerous-media)
