import QtQuick
import QtQuick.Layouts
import "Steam.js" as S

ColumnLayout {
    id: steam
    objectName: "steamPage"
    spacing: compact ? 9 : 14
    readonly property bool compact: width < 640
    readonly property bool wide: width >= 880
    readonly property var mod: shell.modules.find(m => m.name === "steam") || ({})
    readonly property bool running: mod.state === "running" && !mod.paused
    readonly property bool onScreen: visible && Window.window?.visible && Window.window?.visibility !== Window.Minimized
    property bool ready: false
    property bool checking: false
    property bool failedSave: false
    property double clock: Date.now()
    readonly property bool fromDot: shell.listFilter === 5 && tab === 5 && !detail
    property var config: ({})
    readonly property var profile: config.profile || ({})
    readonly property bool connected: !!config.connected
    property var dataSet: ({})
    property var pending: ({})
    property var tasks: ({})
    property bool confirmLoad: false
    readonly property var coverage: dataSet.status?.panel?.coverage
    readonly property bool loadingGames: tasks.target === "populate"
    function loadStatus() {
        view("status", "status", {panel: {}});
    }
    property var status: dataSet.status?.data || ({})
    property int tab: 0
    property string detail: ""
    property string gameKey: ""
    property string wishKey: ""
    property string newsKey: ""
    property string notice: ""
    property bool warning: false
    property string browserApp: ""
    readonly property bool primaryBusy: !!pending.primary
    property int days: 7
    property int priceDays: 14
    property int quick: 0
    property int sort: 0
    property int wishSort: 0
    property string search: ""
    property string wishSearch: ""
    property bool sales: false
    property int genre: 0
    property string category: ""
    property int findingSource: 0
    property int scope: 0
    property string newsType: ""
    property real listY: 0
    property real oldY: 0
    property string activityKey: ""
    property bool showLibraryFilters: false
    property bool showAchievements: false
    property var sessionPeriod: S.period(days)
    property var pricePeriod: S.period(priceDays)
    readonly property var game: dataSet.game?.data || ({})
    readonly property var wish: (dataSet.wishes?.data || []).find(x => x.metadata.game_key === wishKey)
    readonly property var rateView: detail === "game" ? dataSet.game : dataSet.wishes
    readonly property var fx: rateView?.display_fx || ({})
    readonly property string rateIssue: profile.store && profile.country === "KZ" ? S.rateIssue(fx, rateView?.panel?.rate, clock) : ""
    readonly property var sessions: dataSet.sessions?.data || []
    readonly property var stats: dataSet.stats?.data
    readonly property bool live: dataSet.sessions?.sources?.[0]?.state === "fresh"
    readonly property var current: live ? sessions.find(x => x.state === "running") : null
    readonly property string activeTime: current ? S.time(current.observed_seconds) : !profile.activity ? "Наблюдение выключено" : live && dataSet.sessions?.data ? "Нет активной игры" : "Нет свежих данных"
    readonly property var last: sessions.find(x => x.state === "completed")
    readonly property var articles: dataSet.articles?.data || []
    readonly property var selectedNews: articles.find(x => x.news_id === newsKey) || articles[0]
    readonly property var findings: dataSet.findings?.items || []
    readonly property var viewport: shell.briefingScroll
    readonly property bool busy: !!pending.save || primaryBusy || !!pending.sync || !!pending.job || !!tasks.id
    function scrollTop(y) {
        if (viewport)
            viewport.contentY = Math.min(y || 0, Math.max(0, viewport.contentHeight - viewport.height));
    }
    // Follow focus from the innermost list out to the control center's page.
    // As in PR Testing, wait for the layout to settle before mapping coordinates.
    function followFocus() {
        const item = steam.Window.window?.activeFocusItem;
        if (!item || !item.visible || !steam.onScreen)
            return;
        let owner = item;
        const areas = [];
        while (owner && owner !== steam) {
            if (owner instanceof ListView || owner instanceof GridView)
                areas.push(owner);
            owner = owner.parent;
        }
        if (!owner)
            return;
        areas.push(viewport);
        for (const area of areas) {
            const y = item.mapToItem(area.contentItem, 0, 0).y;
            if (y < area.contentY || y + item.height > area.contentY + area.height) {
                const offset = y < area.contentY ? y - 6 : Math.min(y, y + item.height - area.height + 6);
                area.contentY = Math.max(area.originY, Math.min(offset, area.originY + area.contentHeight - area.height));
            }
        }
    }
    Connections {
        target: steam.Window.window
        function onActiveFocusItemChanged() {
            Qt.callLater(steam.followFocus);
        }
    }
    function tell(message, problem) {
        warning = !!problem;
        notice = message;
    }
    function open(url) {
        if (!panel.steam.openLink(url)) {
            tell("Не удалось открыть ссылку Steam.", true);
            return false;
        }
        return true;
    }
    function openSteam(app) {
        const id = String(app);
        browserApp = id;
        if (!panel.steam.openGame(id, false)) {
            tell("Не удалось передать карточку клиенту Steam. Проверьте установку Steam или откройте страницу в браузере.", true);
            return false;
        }
        tell("Карточка передана клиенту Steam. Если она не открылась, доступна страница в браузере.");
        return true;
    }
    function artFor(key, page) {
        return dataSet[page]?.panel?.artwork?.[key] || [];
    }
    function visibleApps() {
        if (detail === "game") return [Number(gameKey.slice(6))];
        if (body.item?.visibleApps) return body.item.visibleApps();
        if (tab !== 0) return [];
        const ids = (dataSet.library?.data || []).slice(0, 4).concat((dataSet.wishes?.data || []).slice(0, 3));
        return ids.map(g => g.metadata.app_id);
    }
    function label(key, page) {
        return dataSet[page || "sessions"]?.panel?.labels?.[key] || {};
    }
    function caption(key, page) {
        return label(key, page).title || "Игра Steam · " + key.slice(6);
    }
    function put(key, result) {
        const values = Object.assign({}, dataSet);
        values[key] = result;
        dataSet = values;
    }
    function ask(key, action, args, secret, append) {
        const entry = {
            ticket: panel.steam.send(action, args || {}, secret || ""),
            action: action,
            target: args?.target,
            append: !!append
        };
        const map = Object.assign({}, pending);
        map[key] = entry;
        pending = map;
    }
    function view(key, name, options, more) {
        let opts = Object.assign({}, options);
        opts.visible = visibleApps().slice(0, 24);
        if (key === "library" || key === "wishes") {
            const rows = dataSet[key]?.data || [];
            if (more === "refresh") {
                if (rows.length > opts.limit && !detail && body.item?.visibleApps) {
                    opts.panel.focus = visibleApps();
                    if (key === "wishes" && wishKey)
                        opts.panel.focus.unshift(Number(wishKey.slice(6)));
                    opts.limit = Math.max(opts.limit, opts.panel.focus.length);
                    opts.panel.shown = rows.map(g => g.metadata.app_id);
                }
                more = false;
            } else if (more) opts.panel.shown = rows.map(g => g.metadata.app_id);
        } else if (more && key !== "game")
            opts.cursor = dataSet[key].next_cursor;
        ask(key, "view", {
            target: "steam_" + name,
            options: opts
        }, "", more);
    }
    function settings() {
        if (running && !pending.settings)
            ask("settings", "settings");
    }
    function library(more) {
        let opts = {
            limit: 18,
            query: search,
            sort: ["last_played", "title", "playtime", "last_played"][sort],
            direction: sort === 1 || sort === 3 ? "asc" : "desc",
            panel: {
                recent: quick === 3 ? "old" : quick === 4 ? "recent" : ""
            }
        };
        if (quick === 1)
            opts.installed = true;
        if (quick === 2)
            opts.played = "never";
        if (genre)
            opts.genre = genre;
        if (category)
            opts.panel.category_label = category;
        view("library", "list_library", opts, more);
    }
    function wishes(more) {
        let opts = {
            limit: 14,
            sort: ["discount", "price", "added", "release"][wishSort],
            include_display_estimate: true,
            panel: {
                search: wishSearch
            }
        };
        if (sales)
            opts.on_sale = true;
        view("wishes", "list_wishlist", opts, more);
    }
    function price(more) {
        if (!wishKey || !profile.store)
            return;
        if (!more)
            pricePeriod = S.period(priceDays);
        view("history", "get_price_history", Object.assign({
            app_id: Number(wishKey.slice(6)),
            panel: {},
            limit: 100
        }, pricePeriod), more);
    }
    function selectWish(key) {
        if (key !== wishKey) {
            wishKey = key;
            put("history", null);
        }
        price();
    }
    function activity(more) {
        const filter = detail === "game" ? gameKey : tab === 3 ? activityKey : "";
        if (!more)
            sessionPeriod = S.period(detail === "game" ? 365 : days);
        let opts = Object.assign({}, sessionPeriod);
        if (filter)
            opts.game_key = filter;
        if (!more && detail !== "game")
            view("stats", "get_activity_stats", Object.assign({
                bucket: "day",
                panel: {}
            }, opts));
        view("sessions", "list_sessions", Object.assign({
            limit: 20,
            panel: {}
        }, opts), more);
    }
    function articlesPage(more) {
        let opts = {
            scope: ["tracked", "library", "wishlist", "interests"][scope],
            limit: 15,
            panel: {}
        };
        if (newsType)
            opts.type = newsType;
        view("articles", "list_news", opts, more);
    }
    function discoveries(more) {
        ask("findings", "findings", {
            key: more ? String(dataSet.findings.next_cursor) : "",
            changes: {
                source: ["steam", null, "github"][tab === 5 ? findingSource : 0]
            }
        }, "", more);
    }
    function gamePage(more) {
        let opts = {
            panel: {},
            game_key: gameKey,
            include_achievements: true,
            include_price: true,
            include_display_estimate: true,
            achievement_limit: 15
        };
        if (more)
            opts.achievement_after = game.achievements.next_cursor;
        view("game", "get_game", opts, more);
    }
    function openGame(key) {
        oldY = viewport?.contentY || 0;
        gameKey = key;
        put("game", null);
        put("sessions", null);
        showAchievements = false;
        detail = "game";
        tell("");
        scrollTop();
        gamePage();
        activity();
    }
    function go(index) {
        if (index === 0) {
            days = 7;
            listY = 0;
            quick = 0;
            search = "";
            genre = 0;
            category = "";
            sort = 0;
            wishSearch = "";
            sales = false;
            wishSort = 0;
            newsType = "";
            scope = 0;
            findingSource = 0;
        }
        checking = false;
        confirmLoad = false;
        tab = index;
        detail = "";
        activityKey = "";
        tell("");
        scrollTop();
        if (connected)
            refresh();
    }
    function back() {
        detail = "";
        tell("");
        activity();
        Qt.callLater(() => scrollTop(oldY));
    }
    function refresh() {
        if (!running || !connected)
            return;
        loadStatus();
        if (detail === "game") {
            gamePage();
            activity();
            if (wishKey === gameKey)
                price();
            return;
        }
        if (tab === 0 || tab === 1)
            library();
        if (tab === 0 || tab === 2 || tab === 6)
            wishes();
        if (tab === 0 || tab === 3)
            activity();
        if (tab === 0 || tab === 4)
            articlesPage();
        if ((tab === 0 || tab === 5) && shell.dotEnabled)
            discoveries();
        if (tab === 5 && !dataSet.wishes)
            wishes();
    }
    function sync(target, app) {
        if (target === "store" || target === "wishlist") {
            if (primaryBusy || pending.save || !running || !connected)
                return;
            tell(target === "store" ? "Обновляем выбранную цену…" : "Обновляем список желаемого…");
            ask("primary", "sync", {target: target, app_id: app || 0, options: {foreground: true}});
            return;
        }
        if (busy)
            return;
        tell("");
        ask("sync", "sync", {
            target: target,
            app_id: app || 0,
            options: target === "populate" ? {visible: visibleApps()} : {}
        });
    }
    function save(action, options, secret) {
        if (!busy) {
            failedSave = false;
            ask("save", action, {
                options: options || {}
            }, secret);
        }
    }
    function accept(key, result, request) {
        if (result.error && !result.state) {
            if (key === "job")
                tasks = ({});
            if (key === "findings" && tab !== 5)
                return;
            if (key === "save")
                failedSave = true;
            if (key === "save" && connected && request.action !== "fx")
                settings();
            if (key === "settings") {
                ready = false;
                config = ({});
                dataSet = ({});
            }
            if (request.action === "view" && !request.append)
                put(key, {
                    error: result.error
                });
            tell(result.error, true);
            return;
        }
        if (key === "settings") {
            config = result;
            if (result.population && !tasks.id) {
                tasks = {id: result.population, target: "populate"};
                poll.restart();
            }
            ready = true;
            if (connected)
                refresh();
        } else if (key === "save") {
            const saved = request.action;
            confirmLoad = false;
            dataSet = ({});
            tasks = ({});
            detail = "";
            wishKey = "";
            gameKey = "";
            scrollTop();
            checking = saved === "connect" || saved === "key";
            tab = 6;
            pending = ({});
            search = "";
            wishSearch = "";
            quick = 0;
            genre = 0;
            category = "";
            sales = false;
            listY = 0;
            newsKey = "";
            activityKey = "";
            if (saved === "clear" || saved === "disconnect") {
                config = ({});
                tab = 0;
                tell(saved === "clear" ? "Локальная история удалена." : "Подключение удалено. История сохранена.");
            } else
                tell("Настройки сохранены.");
            settings();
        } else if (key === "primary") {
            tell(result.state === "succeeded" ? (request.target === "store" ? "Цена проверена." : "Состав желаемого проверен.") : "Steam не ответил вовремя. Сохранённые данные доступны; автоматические проверки идут независимо по правилам источника.", result.state !== "succeeded");
            refresh();
            if (detail === "game" || tab === 2 || tab === 0)
                wishes("refresh");
        } else if (key === "sync") {
            tasks = {
                id: result.job_id,
                target: request.target
            };
            if (request.target === "populate" && tab === 6 && profile.library)
                go(1);
            poll.restart();
        } else if (key === "job") {
            if (["running", "queued"].includes(result.state)) {
                if (result.population) {
                    const done = (result.population.total || 0) * 2 - (result.population.store_remaining ?? result.population.remaining ?? 0) - (result.population.achievements_remaining ?? result.population.remaining ?? 0);
                    const prior = tasks.seen || 0;
                    const firstList = result.population.library_ready && !tasks.summary?.library_ready;
                    const update = firstList || (done > prior && (done - prior >= 8 || result.population.processed < 10 || !!detail)) ||
                        (result.population.store_remaining === 0 && tasks.summary?.store_remaining > 0);
                    tasks = {id: result.job_id, target: "populate", summary: result.population,
                             seen: update ? done : prior};
                    if (update && detail === "game" && !pending.game && !showAchievements) {
                        gamePage();
                    } else if (update && !detail) {
                        if (firstList || !prior || done - prior >= 8) loadStatus();
                        if ((tab === 0 || tab === 1) && !pending.library)
                            library("refresh");
                        if ((tab === 0 || tab === 2) && !pending.wishes)
                            wishes("refresh");
                    }
                }
                poll.restart();
                return;
            }
            const source = tasks.target;
            tasks = ({});
            const partial = result.population && Object.keys(result.population.issues || {}).length > 0;
            tell(S.jobStatus(result, source), result.state !== "succeeded" || partial);
            refresh();
            // An explicit Store/achievement check can change the list behind the card.
            if (detail === "game") {
                if (tab === 0 || tab === 1)
                    library();
                if (tab === 0 || tab === 2 || tab === 5)
                    wishes();
            }
        } else if (key === "seen")
            articlesPage();
        else if (key === "decision")
            discoveries();
        else {
            const previous = dataSet[key];
            if (result.panel?.refresh && previous?.data && result.data) {
                const rows = new Map(previous.data.map(g => [g.metadata.app_id, g]));
                for (const game of result.data) rows.set(game.metadata.app_id, game);
                result.data = result.panel.order.map(id => rows.get(id)).filter(g => !!g);
                for (const field of ["counts", "artwork", "prices"])
                    result.panel[field] = Object.assign({}, previous.panel?.[field], result.panel[field]);
            } else if (request.append && previous && (key === "findings" || result.data)) {
                if (key === "game")
                    result.data.achievements.items = previous.data.achievements.items.concat(result.data.achievements.items);
                else if (key === "history") {
                    result.data.points = result.data.points.concat(previous.data.points);
                    result.data.gaps = result.data.gaps.concat(previous.data.gaps);
                } else if (key === "findings")
                    result.items = previous.items.concat(result.items);
                else {
                    result.data = previous.data.concat(result.data || []);
                    if (result.panel) {
                        for (const field of ["labels", "counts", "artwork", "prices"])
                            result.panel[field] = Object.assign({}, previous.panel?.[field], result.panel[field]);
                    }
                }
            }
            if (key === "status" && previous && tab === 0 && !detail) {
                // Refresh only the changed projection after a background collection.
                if (!pending.library && dataSet.library && JSON.stringify(status.library) !== JSON.stringify(result.data?.library))
                    library();
                if (!pending.articles && dataSet.articles && JSON.stringify(status.news) !== JSON.stringify(result.data?.news))
                    articlesPage();
            }
            if (previous?.data && (key === "library" || key === "wishes" || key === "articles") &&
                    JSON.stringify(result.data) === JSON.stringify(previous.data))
                result.data = previous.data;
            if (key === "findings" && previous && JSON.stringify(result) === JSON.stringify(previous))
                return;
            const list = !detail && ((key === "library" && tab === 1) || (key === "wishes" && tab === 2)) ? body.item?.list : null;
            const y = list?.contentY;
            put(key, result);
            if (list && y > 0) list.contentY = Math.min(y, Math.max(0, list.contentHeight - list.height));
            if (key === "game" && detail === "game" && wishKey === gameKey && !pending.history &&
                    game.price?.value?.observed_at !== previous?.data?.price?.value?.observed_at)
                price();
            if (key === "wishes" && tab === 2 && !detail && !request.append) {
                const chosen = wish ? wishKey : result.data?.[0]?.metadata?.game_key || "";
                const old = previous?.data?.find(g => g.metadata.game_key === chosen);
                if (chosen !== wishKey || (!pending.history && (!dataSet.history ||
                        wish?.price?.value?.observed_at !== old?.price?.value?.observed_at)))
                    selectWish(chosen);
            }
        }
    }
    Connections {
        target: panel.steam
        function onFinished(ticket, result) {
            const key = Object.keys(steam.pending).find(k => steam.pending[k].ticket === ticket);
            if (!key || (!steam.running && !steam.fromDot))
                return;
            const req = steam.pending[key];
            const map = Object.assign({}, steam.pending);
            delete map[key];
            steam.pending = map;
            steam.accept(key, result, req);
        }
    }
    Timer {
        id: poll
        interval: steam.loadingGames && (steam.tasks.summary?.processed || 0) >= 10 ? 1700 : 600
        onTriggered: if (steam.onScreen && steam.tasks.id && !steam.pending.job)
            steam.ask("job", "job", {
                target: steam.tasks.id,
                options: steam.loadingGames ? {visible: steam.visibleApps()} : {}
            })
    }
    onOnScreenChanged: if (onScreen) {
        clock = Date.now();
        if (tasks.id && !pending.job)
            poll.restart();
    }
    Timer {
        interval: 5000
        repeat: true
        running: steam.onScreen && steam.running && steam.connected && steam.detail !== "setup"
        onTriggered: {
            steam.clock = Date.now();
            // The first projection can race the independent NBK collector. Only reread local data.
            const rate = steam.rateView?.panel?.rate;
            const midnight = steam.fx.quote?.effective_date ? Date.parse(steam.fx.quote.effective_date + "T00:00:00+05:00") + 86400000 : 0;
            if (steam.profile.fx?.mode === "auto" && rate && (rate.state === "not_observed" ||
                    (midnight && midnight <= steam.clock && !rate.retry_at) ||
                    (rate.retry_at && Date.parse(rate.retry_at) <= steam.clock) ||
                    (steam.fx.quote && Date.parse(steam.fx.quote.valid_until) <= steam.clock))) {
                if (steam.detail === "game" && !steam.pending.game && !steam.showAchievements)
                    steam.gamePage();
                else if (!steam.detail && [0, 2, 6].includes(steam.tab) && !steam.pending.wishes)
                    steam.wishes("refresh");
            }
            // Re-read persisted primary projections even while a secondary job
            // is active. This timer does not perform network requests.
            if (steam.detail === "game" && !steam.pending.game &&
                    (!steam.showAchievements || (steam.game.achievements?.items.length || 0) <= 15))
                steam.gamePage();
            if (!steam.detail && [0, 2].includes(steam.tab) && !steam.pending.wishes)
                steam.wishes("refresh");
            if (!steam.detail && steam.tab === 1 && !steam.pending.library)
                steam.library("refresh");
            if (!steam.detail && [0, 5].includes(steam.tab) && shell.dotEnabled &&
                    !steam.pending.findings && steam.findings.length <= 20)
                steam.discoveries();
            if (!steam.detail && [0, 4].includes(steam.tab) && !steam.pending.articles && steam.articles.length <= 15)
                steam.articlesPage();
            if (steam.busy) return;
            if (steam.profile.activity && !steam.pending.sessions && (steam.detail === "game" || steam.tab === 0 || steam.tab === 3) && steam.sessions.length <= 20)
                steam.activity();
            if (!steam.pending.status && !steam.detail && [0, 1, 2, 6].includes(steam.tab))
                steam.loadStatus();
        }
    }
    onRunningChanged: {
        if (!running) {
            config = ({});
            dataSet = ({});
            pending = ({});
            tasks = ({});
            ready = false;
            detail = "";
            panel.steam.leave();
        } else if (completed)
            settings();
    }
    property bool completed: false
    Component.onCompleted: {
        completed = true;
        if (shell.listFilter === 5) {
            tab = 5;
            findingSource = 1;
            discoveries();
        }
        settings();
    }
    Component.onDestruction: panel.steam.leave()
    RowLayout {
        Layout.fillWidth: true
        SteamButton {
            text: steam.fromDot ? "Dot" : "Модули"
            glyph: "caret-left"
            variant: "link"
            onClicked: shell.go("modules", steam.fromDot ? "dot" : "")
        }
        Tile {
            visible: !steam.compact
            glyph: "media-games"
            implicitWidth: 30
            implicitHeight: 30
        }
        SteamTitle {
            visible: !steam.compact || !steam.connected
            text: "Marvin Steam"
            size: 22
        }
        Choice {
            visible: steam.compact && steam.connected
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            model: S.tabs
            currentIndex: steam.tab
            enabled: steam.detail !== "setup"
            onActivated: i => steam.go(i)
        }
        Badge {
            visible: !steam.compact || !steam.connected
            text: steam.mod.paused ? "Пауза" : !steam.running ? "Выключен" : steam.connected ? "Подключён" : "Подключение"
            ink: steam.connected && steam.running ? Theme.green : Theme.muted
        }
    }
    Tabs {
        visible: !steam.compact && steam.connected && steam.detail !== "setup"
        Layout.fillWidth: true
        labels: S.tabs
        selected: steam.tab
        tabHeight: 40
        onPick: i => steam.go(i)
    }
    RowLayout {
        visible: !!steam.notice || (steam.busy && !steam.loadingGames)
        Layout.fillWidth: true
        Glyph {
            visible: steam.busy
            symbol: "arrows-clockwise"
            color: Theme.blue
            implicitWidth: 18
            implicitHeight: 18
        }
        SteamNote {
            text: steam.notice || (steam.busy ? "Проверяем данные…" : "")
            color: steam.notice ? (steam.warning ? Theme.amber : Theme.green) : Theme.blue
            strong: true
        }
        SteamButton {
            objectName: "steamBrowserFallback"
            visible: !!steam.browserApp
            text: "В браузере"
            variant: "link"
            onClicked: {
                if (!panel.steam.openGame(steam.browserApp, true))
                    steam.tell("Не удалось открыть браузер.", true);
            }
        }
        SteamButton {
            visible: !steam.busy
            glyph: "x"
            hint: "Скрыть"
            variant: "link"
            onClicked: steam.tell("")
        }
    }
    SteamPopulation {
        visible: steam.connected && steam.running && (steam.loadingGames || steam.confirmLoad)
    }
    Card {
        border.width: 0
        visible: !steam.fromDot && (!steam.running || !steam.ready || !steam.connected && steam.detail !== "setup")
        Layout.fillWidth: true
        SteamTitle {
            text: steam.mod.paused ? "Наблюдение приостановлено" : !steam.running ? "Steam выключен" : !steam.ready ? (steam.pending.settings ? "Читаем настройки…" : "Настройки недоступны") : "Подключите Steam"
        }
        SteamNote {
            text: "Соберите библиотеку, список желаемого и историю игр на этом компьютере. Доступ для Dot и MCP настраивается отдельно."
        }
        SteamButton {
            objectName: "steamStart"
            variant: "primary"
            enabled: !panel.action && (!steam.running || steam.ready)
            text: steam.mod.paused ? "Продолжить" : !steam.running ? "Включить модуль" : "Настроить Steam"
            onClicked: {
                if (steam.mod.paused)
                    panel.pauseModule("steam", true);
                else if (!steam.running)
                    panel.module("steam", true);
                else
                    steam.detail = "setup";
            }
        }
        SteamButton {
            visible: steam.running && !steam.connected
            text: "Проверить подключение"
            variant: "link"
            onClicked: steam.settings()
        }
    }
    Loader {
        id: body
        visible: active
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        active: steam.fromDot || steam.running && steam.ready && (steam.connected || steam.detail === "setup")
        source: !active ? "" : steam.detail === "setup" ? "SteamSetup.qml" : steam.detail === "game" ? "SteamGame.qml" : ["SteamOverview.qml", "SteamLibrary.qml", "SteamWishlist.qml", "SteamSessions.qml", "SteamNews.qml", "SteamFindings.qml", "SteamSettings.qml"][steam.tab]
        onLoaded: if (Theme.motion(body))
            fade.restart()
        NumberAnimation {
            id: fade
            target: body
            property: "opacity"
            from: .45
            to: 1
            duration: Theme.motion(body, true)
        }
    }
    SteamPopulation {
        visible: steam.connected && steam.running && !steam.loadingGames && !steam.confirmLoad && !steam.detail && [0, 1, 2, 6].includes(steam.tab) && !!(steam.profile.library || steam.profile.wishlist)
    }

}
