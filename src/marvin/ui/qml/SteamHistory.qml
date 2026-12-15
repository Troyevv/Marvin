import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

GridLayout {
    id: historyBox
    objectName: "steamHistory"
    Layout.fillWidth: true
    columns: steam.wide ? 2 : 1
    columnSpacing: 12
    rowSpacing: 12
    readonly property var info: steam.dataSet.history?.data
    readonly property var points: info?.points || []
    readonly property var price: (steam.detail === "game" ? steam.game : steam.wish)?.price?.value
    readonly property var minPrice: info?.minimum_observed
    Card {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 3
        Layout.minimumWidth: 0
        pad: 14
        GridLayout {
            columns: steam.compact ? 1 : 2
            Layout.fillWidth: true
            SteamTitle {
                text: "История цены · " + S.title((steam.detail === "game" ? steam.game : steam.wish)?.metadata)
            }
            Choice {
                model: ["14 дней", "30 дней", "90 дней", "За год"]
                currentIndex: [14, 30, 90, 365].indexOf(steam.priceDays)
                onActivated: i => {
                    steam.priceDays = [14, 30, 90, 365][i];
                    steam.price();
                }
            }
        }
        SteamNote {
            text: historyBox.info ? S.countries[S.regions.indexOf(historyBox.info.country)] + " · " + historyBox.info.currency : steam.pending.history ? "Загружаем историю…" : steam.dataSet.history?.error || "Нет зафиксированных цен этого региона."
        }
        Canvas {
            id: plot
            visible: historyBox.points.length > 0
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitHeight: 134
            property var entries: historyBox.points
            property color ink: Theme.blue
            property color muted: Theme.muted
            onEntriesChanged: requestPaint()
            onInkChanged: requestPaint()
            onWidthChanged: requestPaint()
            onVisibleChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d");
                ctx.reset();
                if (!entries.length || width < 100 || !historyBox.info)
                    return;
                const a = Date.parse(steam.pricePeriod.from), b = Date.parse(steam.pricePeriod.to);
                const amounts = entries.map(p => S.amount(p.current));
                const low = Math.min(...amounts), high = Math.max(...amounts);
                const start = 90, w = width - start - 6;
                const x = t => start + (t - a) * w / (b - a);
                const y = n => low === high ? 52 : 91 - (n - low) * 76 / (high - low);
                ctx.font = "12px sans-serif";
                ctx.fillStyle = muted;
                for (const n of low === high ? [low] : [low, high]) {
                    ctx.fillText(S.money(entries[amounts.indexOf(n)].current), 1, y(n) + 4);
                    ctx.strokeStyle = Theme.border;
                    ctx.beginPath();
                    ctx.moveTo(start, y(n));
                    ctx.lineTo(width - 2, y(n));
                    ctx.stroke();
                }
                const gaps = historyBox.info.gaps.map(g => [Date.parse(g.from), Date.parse(g.to)]);
                ctx.fillStyle = ink;
                ctx.strokeStyle = ink;
                ctx.lineWidth = 2;
                for (let i = 0; i < entries.length; i++) {
                    const t = Date.parse(entries[i].observed_at), at = x(t), level = y(amounts[i]);
                    if (i) {
                        const prev = Date.parse(entries[i - 1].observed_at);
                        if (!gaps.some(g => g[0] < t && g[1] > prev)) {
                            ctx.beginPath();
                            ctx.moveTo(x(prev), y(amounts[i - 1]));
                            ctx.lineTo(at, y(amounts[i - 1]));
                            ctx.lineTo(at, level);
                            ctx.stroke();
                        }
                    }
                    ctx.beginPath();
                    ctx.arc(at, level, 3, 0, Math.PI * 2);
                    ctx.fill();
                }
                ctx.fillStyle = muted;
                ctx.fillText(S.stamp(a, "d MMM"), start - 10, 122);
                ctx.fillText(S.stamp(b, "d MMM"), width - 51, 122);
            }
        }
        SteamNote {
            text: historyBox.points.length === 1 ? "Одно наблюдение · " + S.stamp(historyBox.points[0].observed_at) : ""
        }
        SteamNote {
            text: historyBox.info?.gaps.length ? "Разрывы на графике — интервалы без наблюдений." : ""
        }
        SteamButton {
            visible: !!steam.dataSet.history?.next_cursor
            text: "Загрузить ещё точки"
            enabled: !steam.pending.history
            onClicked: steam.price(true)
        }
    }
    Card {
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 2
        Layout.minimumWidth: 0
        pad: 14
        spacing: 10
        SteamTitle {
            text: "Статистика цены"
        }
        SteamNote {
            text: "Минимум среди наблюдений" + (historyBox.minPrice ? " · " + S.stamp(historyBox.minPrice.observed_at) : "")
        }
        SteamTitle {
            text: historyBox.minPrice ? S.money(historyBox.minPrice.amount) : "Нет данных"
            size: 22
            color: Theme.blue
        }
        SteamNote {
            text: "Цена до скидки в Steam · " + (historyBox.price?.discount_pct ? S.money(historyBox.price.reference) : historyBox.price?.discount_pct === 0 ? "без скидки" : "нет данных")
        }
        SteamNote {
            text: "Предыдущее наблюдение · " + (historyBox.price?.previous_observed ? S.stamp(historyBox.price.previous_observed_at) + " · " + S.money(historyBox.price.previous_observed) : "нет данных")
        }
        SteamNote {
            text: historyBox.price ? "Последняя проверка · " + S.stamp(historyBox.price.observed_at) : ""
        }
    }
}
