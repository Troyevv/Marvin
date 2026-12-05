# EDGPT в полёте · COVAS Command

Владелец согласовал архитектуру PR #111, художественный планшет и дизайн-систему COVAS v1.0, а также визуальную концепцию шести предметных разделов. На согласовании единый экран «Навигация». Карта, последовательность прыжков и прогноз топлива показывают один маршрут и один выбранный узел.

**[Интерактивный Command](command/COVAS-Command.html)** · [Сценарий проверки навигации и все разделы](command/README.md) · [Ранее согласованный исходник навигации v1.0](command/approved/prototypes/COVAS-Navigation-v1.0.html).

![Выбрана Sol. Остаток на подходе, требуемый запас и ближайший прыжок видны одновременно](command/frames/navigation-sol.webp)

| Для ревью | Материал |
|---|---|
| Художественный эталон, боковой прибор, два предпочтительных варианта Command и оригиналы передачи | [Пакет и происхождение](command/README.md#какие-материалы-использовать) |
| Компоненты, модели Qt, единая ревизия HUD и Command, правила ввода и профили | [Дизайн-система и архитектура](command/system.md) |
| Добавочная польза, доступность данных, приоритет и условия снятия | [Разделы Command](command/sections.md) · [матрица всех S01–S100](scenarios.md) |
| Реальные источники, интервалы топлива/SCO, остановки, станция и экзобиология | [Производные показатели](estimates.md) · [аудит поверхностей](architecture.md) |
| Снимок миссий на входе и разрыв EDGPT → Dot | [Воспроизведение #105 и пути значимого события](startup.md) |
| Очерёдность, кадры Chromium, приёмка двух профилей и реальные измерения | [План Command](command/verification.md) · [общая матрица проверок](acceptance.md) |

Предыдущая редакция сохраняет диагностическую и историческую ценность. Для COVAS художественный эталон теперь задаёт переданный владельцем пакет. Концепция MARVIN имеет собственный статус и отдельную приёмку. [Материалы второй редакции по зафиксированному коммиту](https://github.com/Troyevv/Marvin/blob/1b60f55f56c768dae55071c70e6286ab9a09baf6/docs/design/edgpt-flight/README.md)

## Происхождение изображений

Кабина спокойного полёта — иллюстрация на странице PDF 39 [руководства Frontier](https://hosting.zaonce.net/elite/website/assets/ELITE-DANGEROUS-GAME-MANUAL.pdf), 1453×915 без растяжения. Кадры [подхода к VO Dock](https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/359320/ss_4e5dd596e31a5342497f873068d4d0bd48349548.1920x1080.jpg) и [боя](https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/359320/ss_ae44ddd3966a26c5f5f431472eff949eaef329cd.1920x1080.jpg) — скриншоты Frontier из [официальной галереи игры](https://store.steampowered.com/app/359320/Elite_Dangerous/), 1920×1080. Elite Dangerous и игровая графика © Frontier Developments plc. Все права на игровые материалы принадлежат правообладателям. Композиции служат только для обсуждения интерфейса, не входят в поставку Marvin. У проекта нет аффилиации с Frontier. [Правила использования игровых материалов](https://customersupport.frontier.co.uk/hc/en-us/articles/4404292442642-How-can-I-use-Elite-Dangerous-media)
