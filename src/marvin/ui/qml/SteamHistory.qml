import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

GridLayout {
    id: historyBox
    objectName: "steamHistory"
    Layout.fillWidth: true
    columns: width >= 880 && (!!price || points.length > 0) ? 2 : 1
    columnSpacing: 12
    rowSpacing: 12
    readonly property var info: steam.dataSet.history?.data
    readonly property var points: info?.points || []
    readonly property var price: (steam.detail === "game" ? steam.game : steam.wish)?.price?.value
    readonly property var minPrice: info?.minimum_observed
    Card {
        border.width: 0
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 3
        Layout.minimumWidth: 0
        pad: 14
        spacing: 6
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
            opacity: plot.sample ? 0 : 1
            text: historyBox.info && !historyBox.points.length ? "За этот период нет наблюдений." : historyBox.info ? S.countries[S.regions.indexOf(historyBox.info.country)] + " · " + historyBox.info.currency : steam.pending.history ? "Загружаем историю…" : steam.dataSet.history?.error || "Нет зафиксированных цен этого региона."
        }
        Canvas {
            id: plot
            objectName: "steamPricePlot"
            visible: historyBox.points.length > 1
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            implicitHeight: 132
            readonly property double startTime: steam.dataSet.history?.next_cursor && entries.length ?
                Date.parse(entries[0].observed_at) : Date.parse(steam.pricePeriod.from)
            readonly property double endTime: Date.parse(steam.pricePeriod.to)
            readonly property int inset: 91
            property int cursor: -1
            readonly property var sample: entries[cursor]
            function xAt(t) {
                return inset + (t - startTime) * (width - inset - 9) / (endTime - startTime);
            }
            function nearest(at) {
                let index = -1, distance = 15;
                for (let i = 0; i < entries.length; i++) {
                    const delta = Math.abs(xAt(Date.parse(entries[i].observed_at)) - at);
                    if (delta < distance) {
                        distance = delta;
                        index = i;
                    }
                }
                return index;
            }
            HoverHandler {
                onPointChanged: if (hovered)
                    plot.cursor = plot.nearest(point.position.x)
                onHoveredChanged: plot.cursor = hovered ? plot.nearest(point.position.x) : -1
            }
            activeFocusOnTab: true
            Accessible.name: sample ? S.money(sample.current) + " · " + S.stamp(sample.observed_at) : "История цены. Выберите наблюдение стрелками."
            Keys.onLeftPressed: cursor = Math.max(0, cursor - 1)
            Keys.onRightPressed: cursor = Math.min(entries.length - 1, cursor + 1)
            onActiveFocusChanged: cursor = activeFocus ? 0 : -1
            onCursorChanged: requestPaint()
            Rectangle {
                visible: !!plot.sample
                width: tip.implicitWidth + 20
                height: 29
                radius: 7
                color: Theme.blue
                y: -22
                x: plot.sample ? Math.max(0, Math.min(plot.width - width, plot.xAt(Date.parse(plot.sample.observed_at)) - width / 2)) : 0
                Txt {
                    id: tip
                    anchors.centerIn: parent
                    strong: true
                    size: 13
                    color: Theme.bg
                    text: plot.sample ? plot.Accessible.name : ""
                }
            }
            property var entries: historyBox.points
            property color ink: Theme.blue
            property color muted: Theme.muted
            onEntriesChanged: {
                cursor = -1;
                requestPaint();
            }
            onStartTimeChanged: requestPaint()
            onInkChanged: requestPaint()
            onWidthChanged: requestPaint()
            onVisibleChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d");
                ctx.reset();
                if (!entries.length || width < 100 || !historyBox.info)
                    return;
                const a = startTime, b = endTime;
                const amounts = entries.map(p => S.amount(p.current));
                const low = Math.min(...amounts), high = Math.max(...amounts);
                const start = inset;
                const y = n => low === high ? 52 : 91 - (n - low) * 76 / (high - low);
                ctx.font = "13px " + Theme.family;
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
                for (const gap of gaps) {
                    ctx.fillStyle = Qt.alpha(muted, .07);
                    ctx.fillRect(Math.max(start, xAt(gap[0])), 8, Math.min(width - 6, xAt(gap[1])) - Math.max(start, xAt(gap[0])), 92);
                }
                ctx.lineWidth = 2.5;
                for (let i = 0; i < entries.length; i++) {
                    const t = Date.parse(entries[i].observed_at), at = xAt(t), level = y(amounts[i]);
                    if (i) {
                        const prev = Date.parse(entries[i - 1].observed_at);
                        if (!gaps.some(g => g[0] < t && g[1] > prev)) {
                            ctx.beginPath();
                            ctx.strokeStyle = ink;
                            ctx.moveTo(xAt(prev), y(amounts[i - 1]));
                            ctx.lineTo(at, y(amounts[i - 1]));
                            ctx.lineTo(at, level);
                            ctx.stroke();
                        }
                    }
                    if (cursor === i) {
                        ctx.strokeStyle = muted;
                        ctx.lineWidth = 1;
                        ctx.beginPath();
                        ctx.moveTo(at, 7);
                        ctx.lineTo(at, 103);
                        ctx.stroke();
                        ctx.lineWidth = 2.5;
                    }
                    ctx.fillStyle = cursor === i ? Theme.text : ink;
                    ctx.beginPath();
                    ctx.arc(at, level, cursor === i ? 6 : 3.5, 0, Math.PI * 2);
                    ctx.fill();
                }
                ctx.fillStyle = muted;
                const ticks = Math.max(1, Math.min(6, Math.floor((width - start) / 115)));
                for (let j = 0; j <= ticks; j++) {
                    const tick = a + j * (b - a) / ticks;
                    const label = S.stamp(tick, "d MMM");
                    const size = ctx.measureText(label).width;
                    ctx.fillText(label, Math.min(width - size - 1, xAt(tick) - size / 2), 123);
                }
            }
        }
        SteamNote {
            objectName: "steamFirstObservation"
            text: historyBox.points.length === 1 ? "Одно наблюдение Marvin за период · " + S.stamp(historyBox.points[0].observed_at) + " · " + S.money(historyBox.points[0].current) + ". График появится после следующей проверки цены." : ""
        }
        SteamNote {
            text: historyBox.points.length > 1 && historyBox.info?.gaps.length ? "Разрывы на графике — интервалы без наблюдений." : ""
        }
        SteamButton {
            visible: !!steam.dataSet.history?.next_cursor
            text: "Показать более ранние цены"
            enabled: !steam.pending.history
            onClicked: steam.price(true)
        }
    }
    Card {
        visible: !!historyBox.price || historyBox.points.length > 0
        border.width: 0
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
            visible: historyBox.points.length > 1
            text: "Минимум Marvin за период" + (historyBox.minPrice ? " · " + S.stamp(historyBox.minPrice.observed_at) : "")
        }
        SteamTitle {
            visible: historyBox.points.length > 1
            text: historyBox.minPrice ? S.money(historyBox.minPrice.amount) : "Нет данных"
            size: 28
            color: Theme.blue
        }
        Flow {
            visible: !!historyBox.price
            Layout.fillWidth: true
            spacing: 10
            Txt {
                visible: !!historyBox.price?.discount_pct && !!historyBox.price?.reference
                text: S.money(historyBox.price?.reference)
                font.strikeout: true
                color: Theme.muted
            }
            Txt { text: S.money(historyBox.price?.current); strong: true; color: Theme.green }
            Badge { visible: !!historyBox.price?.discount_pct; text: "−" + (historyBox.price?.discount_pct || "") + " %"; ink: Theme.green }
            Txt {
                objectName: "steamHistoryEstimate"
                text: S.estimate(steam.detail === "game" ? steam.game : steam.wish, steam.detail === "game" ? steam.dataSet.game?.display_fx : steam.fx, steam.clock)
                visible: !!text
                color: Theme.muted
            }
        }
        SteamNote {
            visible: !!historyBox.price?.previous_observed
            text: "Предыдущее наблюдение · " + (historyBox.price?.previous_observed ? S.stamp(historyBox.price.previous_observed_at) + " · " + S.money(historyBox.price.previous_observed) : "нет данных")
        }
        SteamNote {
            text: historyBox.price ? "Последняя проверка · " + S.stamp(historyBox.price.observed_at) : ""
        }
    }
}
