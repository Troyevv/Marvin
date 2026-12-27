import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories
import "Steam.js" as Games

ColumnLayout {
    id: daily
    objectName: "dailyBriefing"
    spacing: 18
    property alias dotBerth: companionSlot
    function revealAt(start, end) {
        return shell.dotPassage.moving ? shell.dotPassage.stage(start,end) : 1;
    }
    property date clock: new Date()
    readonly property var snapshot: panel.dot
    readonly property var report: snapshot.report || ({})
    readonly property string serializedCards: JSON.stringify(report.cards || [])
    readonly property var cards: JSON.parse(serializedCards)
    readonly property var shown: {
        if (report.family) return cards.map(c => c.category);
        const choices = (snapshot.preferences?.categories || Object.keys(Categories.labels)).slice();
        if (snapshot.preferences?.server_briefing)
            choices.splice(choices.includes("system") ? choices.indexOf("system") + 1 : choices.length, 0, "server");
        return choices.concat(["steam"]);
    }
    readonly property var steamStatus: panel.dotReadFailed ? {state:"unavailable"} : snapshot.steam || {state:"not_observed"}
    readonly property var steamEvent: cards.find(c => c.category === "steam")
    readonly property bool stale: !!report.valid_until && Date.parse(report.valid_until) <= clock.getTime()
    readonly property var history: snapshot.history || []
    readonly property var received: history.find(r => r.id === report.briefing_id)?.received
    readonly property bool wide: width >= 820
    readonly property string status: {
        if (panel.dotReadFailed)
            return report.briefing_id ? "Последняя сохранённая сводка" : "Сводка недоступна";
        if (shell.waitingBriefing) {
            if (generation.state === "waiting_permission") return "Требуется разрешение";
            if (generation.state === "waiting_registration") return "Ожидание подключения";
            return "Ожидаем публикацию";
        }
        if (!report.briefing_id) return "Публикаций пока нет";
        if (stale) return "Сводка устарела";
        return shell.selectedBriefing ? "Сводка из истории" : "Свежая сводка";
    }
    readonly property var generation: panel.dot.generation || ({})
    readonly property bool inFlight: ["waiting","waiting_registration","waiting_permission","sending","retry","delivered","running"].includes(generation.state)
    readonly property bool superseded: !!report.briefing_id && !stale && !inFlight
        && Date.parse(received) >= (generation.created || 0) * 1000
    readonly property string generationLabel: snapshot.state === "pr_testing" ? Categories.isolated : shell.selectedBriefing || superseded ? "" : ({
        waiting: "Запрос поставлен в очередь",
        waiting_registration: "Ожидаем регистрацию получателя. Проверьте подключение брифингов в настройках Dot.",
        waiting_permission: "Для запроса брифинга нужно локальное разрешение на события Dot.",
        sending: "Передаём запрос", retry: "Доставка не подтверждена · повторная попытка",
        delivered: "Запрос доставлен · ожидаем публикацию", running: "Dot подтвердил начало формирования",
        failed: "Не удалось доставить запрос", expired: generation.attempts === 0 ? "Время ожидания истекло без отправки. Проверьте подключение и обновите брифинг." : "Время ожидания публикации истекло",
        recipient_changed: "Получатель изменился · обновите брифинг", cancelled: "Запрос отменён",
        published: "Запрошенный брифинг опубликован", late: "Брифинг получен после срока"
    })[generation.state] || ""
    property real editionOpacity: 1
    property string selectedCategory: ""
    function selectCategory(category) {
        selectedCategory = category;
        const index = cards.findIndex(c => c.category === category);
        Qt.callLater(() => {
            const item = category === "steam" ? steamDetail : index < 0 ? missing : stories.itemAt(index);
            if (item) { item.forceActiveFocus(Qt.OtherFocusReason); shell.scrollBriefingTo(item, true); }
        });
    }
    property bool allHistory: false
    readonly property string edition: report.briefing_id || ""
    // Associate the swapped frame with the edition present before scene synchronization.
    readonly property string paintEdition: visible && width > 0 && height > 0 && shell.visible && shell.visibility !== Window.Minimized
        && shell.page === "briefing" && !shell.booting && !shell.dotPassage.moving
        && cards.length && !report.displayed_at ? edition : ""
    property string preparedEdition: ""
    property string submittedEdition: ""
    property string failedEdition: ""
    function requestEditionFrame() {
        if (paintEdition && submittedEdition !== paintEdition)
            shell.update();
    }
    onPaintEditionChanged: {
        preparedEdition = "";
        // Eligibility may change after layout/animation has posted the last frame.
        // Ask for scene rendering, then wait for the real swap below.
        Qt.callLater(requestEditionFrame);
    }
    Connections {
        target: daily.paintEdition && daily.submittedEdition !== daily.paintEdition ? shell : null
        function onAfterAnimating() { daily.preparedEdition = daily.paintEdition }
        function onFrameSwapped() {
            const id = daily.paintEdition;
            if (!id || daily.preparedEdition !== id || daily.submittedEdition === id) return;
            // Disconnecting cannot retract a queued swap. Reserve this edition
            // before calling the panel, including during reentrant GUI delivery.
            daily.submittedEdition = id;
            if (!panel.confirmBriefingFrame(id) && daily.submittedEdition === id)
                daily.submittedEdition = "";
        }
    }
    Connections {
        target: panel
        function onBriefingFrameFailed(edition) {
            if (edition === daily.submittedEdition)
                daily.failedEdition = edition;
        }
        function onDotLoaded(action) {
            // A read can have started before the receipt write. Only retry a failed write.
            if (action === "read" && daily.paintEdition && daily.failedEdition === daily.paintEdition) {
                daily.failedEdition = "";
                daily.submittedEdition = "";
                daily.preparedEdition = "";
                Qt.callLater(daily.requestEditionFrame);
            }
        }
    }
    onEditionChanged: if (edition && !shell.dotPassage.moving && Theme.motion(daily, true) > 0)
        reveal.restart()
    NumberAnimation {
        id: reveal
        target: daily
        property: "editionOpacity"
        from: .25
        to: 1
        duration: Theme.motion(daily, true)
        easing.type: Theme.easing
    }
    Timer {
        running: daily.visible
        interval: 1000
        repeat: true
        onTriggered: daily.clock = new Date()
    }
    Shortcut {
        sequence: "Escape"
        context: Qt.WindowShortcut
        enabled: daily.visible && shell.active && !shell.booting
        onActivated: shell.closeBriefing()
    }
    Heading {
        Layout.fillWidth: true
        title: "Ежедневный брифинг"
        MarvinButton {
            text: shell.waitingBriefing ? "Пропустить" : "К обзору"
            glyph: "caret-right"
            hint: "Esc"
            onClicked: shell.closeBriefing()
        }
    }
    RowLayout {
        Layout.fillWidth: true
        Txt { Layout.fillWidth: true; text: daily.generationLabel; color: Theme.muted }
        MarvinButton {
            objectName: "refreshDailyBriefing"
            text: "Обновить брифинг"; glyph: "arrows-clockwise"; enabled: shell.dotEnabled && daily.snapshot.state !== "pr_testing" && !daily.inFlight
            onClicked: { shell.selectedBriefing = ""; panel.dotAction("refresh_briefing", "", {}); }
        }
    }
    Notice {
        Layout.fillWidth: true
        visible: panel.dotReadFailed
        warning: true
        message: "Не удалось обновить сведения с устройства."
        MarvinButton {
            text: "Повторить"
            glyph: "arrows-clockwise"
            onClicked: panel.dotAction("read", shell.selectedBriefing, {})
        }
    }
    Rectangle {
        Layout.fillWidth: true
        implicitHeight: hero.implicitHeight + 48
        radius: 12
        border.color: Theme.border
        gradient: Gradient {
            orientation: Gradient.Horizontal
            GradientStop {
                position: 0
                color: Theme.selected
            }
            GradientStop {
                position: .72
                color: Theme.surface
            }
        }
        DotField {
            anchors {
                right: parent.right
                top: parent.top
                bottom: parent.bottom
                margins: 1
            }
            width: Math.min(parent.width * .50, 550)
            visible: daily.wide
        }
        GridLayout {
            id: hero
            anchors {
                verticalCenter: parent.verticalCenter
                left: parent.left
                right: parent.right
                margins: 24
            }
            columns: daily.wide ? 3 : 1
            columnSpacing: 30
            rowSpacing: 14
            ColumnLayout {
                Layout.preferredWidth: daily.wide ? 320 : 160
                spacing: 3
                RowLayout {
                    Item {
                        id: companionSlot
                        objectName: "dailyDotBerth"
                        Layout.preferredWidth: 68
                        Layout.preferredHeight: 68
                    }
                    Txt {
                        text: "Dot"
                        size: 18
                        strong: true
                    }
                }
                Txt {
                    opacity: daily.revealAt(.62,.80)
                    text: daily.clock.toLocaleDateString(Qt.locale("ru_RU"), "dddd, d MMMM yyyy")
                    size: 16
                    color: Theme.blue
                    font.capitalization: Font.Capitalize
                }
                Txt {
                    opacity: daily.revealAt(.60,.78)
                    text: Qt.formatTime(daily.clock, "HH:mm:ss")
                    size: daily.wide ? 76 : 48
                    font.letterSpacing: -1.6
                    strong: true
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 8
                opacity: daily.revealAt(.66,.84)
                RowLayout {
                    Glyph {
                        symbol: shell.waitingBriefing ? "timer" : daily.stale ? "clock-counter-clockwise" : daily.report.briefing_id ? "check-circle" : "archive"
                        color: daily.stale ? Theme.amber : Theme.blue
                    }
                    Txt {
                        text: daily.status
                        size: daily.wide ? 24 : 21
                        strong: true
                        Layout.fillWidth: true
                    }
                }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.muted
                    text: daily.report.generated_at ? "Сформирована " + Categories.stamp(daily.report.generated_at) + " по времени устройства · Часовой пояс выпуска " + daily.report.timezone : panel.dotReadFailed ? "Связь с хранилищем брифингов прервана." : !daily.snapshot.enabled ? "Dot выключен. Сохранённых брифингов на устройстве нет." : "Сводка появится, когда получатель опубликует её через Gateway."
                }
                Rectangle {
                    visible: !!daily.report.valid_until && !!daily.report.generated_at
                    Layout.fillWidth: true
                    Layout.maximumWidth: 420
                    implicitHeight: 4
                    radius: 2
                    color: Theme.border
                    readonly property real fraction: {
                        const from = Date.parse(daily.report.generated_at), to = Date.parse(daily.report.valid_until);
                        return to > from ? Math.max(0, Math.min(1, (daily.clock.getTime() - from) / (to - from))) : 0;
                    }
                    Rectangle {
                        width: parent.width * parent.fraction
                        height: parent.height
                        radius: 2
                        color: daily.stale ? Theme.amber : Theme.blue
                    }
                }
                Txt {
                    visible: !!daily.report.valid_until
                    text: "Сводка актуальна до " + Categories.stamp(daily.report.valid_until)
                    size: 14
                    color: daily.stale ? Theme.amber : Theme.muted
                    Layout.fillWidth: true
                }
                Txt {
                    visible: !!daily.received
                    text: "Получена на устройстве " + Categories.stamp(daily.received)
                    size: 14
                    color: Theme.muted
                    Layout.fillWidth: true
                }
            }
            DotSync {
                visible: daily.wide && shell.waitingBriefing
                showMark: false
                phase: "waiting"
                Layout.preferredWidth: 164
                Layout.preferredHeight: 108
            }
            DotSignal {
                visible: daily.wide && !shell.waitingBriefing
                Layout.preferredWidth: 164
                Layout.preferredHeight: 126
                count: daily.cards.length
                total: daily.shown.length
                caption: "в сводке"
                waiting: shell.waitingBriefing
            }
        }
    }
    MarvinButton {
        visible: !!shell.selectedBriefing && !!daily.history.length && daily.history[0].id !== shell.selectedBriefing
        text: "Открыть последнюю публикацию"
        onClicked: shell.openBriefing()
    }
    GridLayout {
        Layout.fillWidth: true
        columns: daily.wide ? 2 : 1
        columnSpacing: 18
        rowSpacing: 16
        ColumnLayout {
            id: articles
            Layout.row: daily.wide ? 0 : 1
            Layout.column: 0
            opacity: daily.editionOpacity * daily.revealAt(.68,.89)
            transform: Translate { y: 18 * (1 - daily.revealAt(.68,.89)) }
            Layout.fillWidth: true
            Layout.preferredWidth: 780
            Layout.alignment: Qt.AlignTop
            spacing: 12
            Txt {
                text: "Главное в сводке"
                strong: true
                size: 22
            }
            Repeater {
                id: stories
                model: daily.cards
                Rectangle {
                    id: story
                    required property var modelData
                    required property int index
                    readonly property var entry: modelData
                    readonly property color ink: Categories.colors[entry.category] || Theme.blue
                    objectName: "story-" + entry.category
                    readonly property string observation: Categories.observation(entry, daily.clock.getTime())
                    readonly property real until: Categories.deadline(entry)
                    Layout.fillWidth: true
                    implicitHeight: copy.implicitHeight + 36
                    color: Qt.tint(Theme.surface, Qt.rgba(ink.r, ink.g, ink.b, .055))
                    border.color: daily.selectedCategory === entry.category ? ink : Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .18))
                    radius: 10
                    Rectangle {
                        x: 0
                        y: 19
                        width: 3
                        height: Math.min(46, parent.height - 38)
                        color: story.ink
                        radius: 1
                    }
                    ColumnLayout {
                        id: copy
                        anchors {
                            left: parent.left
                            right: parent.right
                            verticalCenter: parent.verticalCenter
                            margins: 20
                        }
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true
                            Glyph {
                                symbol: Categories.icons[story.entry.category]
                                color: story.ink
                            }
                            Txt {
                                text: Categories.label(story.entry.category)
                                color: story.ink
                                strong: true
                                Layout.fillWidth: true
                            }
                            Badge {
                                visible: story.entry.severity !== "info"
                                text: Categories.levels[story.entry.severity] || ""
                                ink: story.entry.severity === "critical" ? Theme.danger : Theme.amber
                            }
                        }
                        Txt {
                            text: story.entry.title
                            strong: true
                            size: story.index === 0 ? 27 : 21
                            Layout.fillWidth: true
                        }
                        Txt {
                            Layout.fillWidth: true
                            size: 18
                            text: story.entry.text
                        }
                        Loader {
                            Layout.fillWidth: true
                            Layout.preferredHeight: item ? item.naturalHeight : 0
                            active: !!story.entry.rich_response?.blocks?.length
                            visible: active
                            sourceComponent: RichBody {
                                rich: story.entry.rich_response || ({})
                                textSize: 18
                                interactive: false
                            }
                        }
                        StatusLabel {
                            Layout.fillWidth: true; glyph: story.observation === "fresh" ? "check-circle" : "clock"
                            ink: story.observation === "fresh" ? Theme.green : Theme.amber
                            label: Categories.observations[story.observation]
                        }
                        Pair { Layout.fillWidth: true; label: "Источник"; value: story.entry.provenance }
                        Pair {
                            Layout.fillWidth: true; label: story.entry.observations?.length ? "Время по данным автора" : "Наблюдение"
                            value: Categories.stamp(story.entry.observed_at)
                        }
                        Pair { visible: Number.isFinite(story.until); Layout.fillWidth: true; label: "Актуально до"; value: Categories.stamp(story.until) }
                        Repeater {
                            model: story.entry.observations || []
                            ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 3
                                readonly property bool expired: modelData.expires != null && daily.clock.getTime() >= modelData.expires * 1000
                                Txt { Layout.fillWidth: true; text: modelData.summary }
                                StatusLabel {
                                    Layout.fillWidth: true; glyph: "clock"; ink: expired ? Theme.amber : Theme.muted
                                    label: modelData.observed == null ? "Время измерения неизвестно" : Categories.stamp(modelData.observed*1000)
                                }
                                Pair {
                                    visible: modelData.expires != null; Layout.fillWidth: true
                                    label: expired ? "Срок истёк" : "Актуально до"; value: Categories.stamp(modelData.expires*1000)
                                }
                            }
                        }
                        Repeater {
                            model: story.entry.links || []
                            AbstractButton {
                                id: source
                                required property var modelData
                                required property int index
                                objectName: "storyLink-" + story.entry.category + "-" + index
                                Layout.fillWidth: true
                                implicitHeight: Math.max(28, contentItem.implicitHeight)
                                Accessible.name: modelData.label
                                hoverEnabled: true
                                contentItem: RowLayout {
                                    spacing: 8
                                    Glyph { symbol: "link"; color: Theme.blue; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                                    Txt {
                                        Layout.fillWidth: true; text: source.modelData.label; color: Theme.blue
                                        font.underline: source.hovered || source.visualFocus
                                    }
                                }
                                onClicked: panel.link(modelData.url)
                            }
                        }
                        MarvinButton {
                            objectName: "backToCategories-" + story.entry.category
                            variant: "link"; glyph: "list-checks"; text: "К категориям"
                            onClicked: { categoryGrid.forceActiveFocus(); shell.scrollBriefingTo(daily.wide ? articles : categoryGrid); }
                        }
                    }
                }
            }
            Card {
                id: steamDetail
                objectName: "dotSteamDetail"
                visible: daily.selectedCategory === "steam"
                Layout.fillWidth: true
                RowLayout {
                    Layout.fillWidth: true
                    Glyph { symbol: "media-games"; color: Theme.blue }
                    Txt { text: "Сводка Steam"; strong: true; size: 22; Layout.fillWidth: true }
                }
                Txt {
                    Layout.fillWidth: true
                    color: Theme.blue
                    objectName: "dotSteamCoverage"
                    text: Categories.steamState(daily.steamStatus, daily.clock.getTime())
                }
                Txt {
                    Layout.fillWidth: true
                    text: ({disabled:"Включите мониторинг и источник Steam в настройках Dot.",
                        stopped:"Проверьте, включены ли модули Dot и Steam.",
                        disconnected:"Подключите профиль Steam для начала наблюдений.",
                        permission_denied:"Разрешите чтение нужных разделов Steam."})[daily.steamStatus.state] ||
                        (daily.steamEvent ? "Карточка Steam находится в общей сводке." :
                        daily.report.briefing_id ? "Сводка Steam временно недоступна." : "Пока нет опубликованного брифинга.")
                    color: Theme.muted
                }
                Repeater {
                    model: daily.steamStatus.rows || []
                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        title: ({library:"Библиотека", wishlist:"Желаемое", activity:"Игровые сессии",
                                 store:"Карточки и цены", achievements:"Достижения", news:"Новости"})[modelData.name] +
                               (modelData.count != null ? " · " + modelData.count + (modelData.total != null ? " из " + modelData.total : "") : "")
                        description: [modelData.state === "permission_denied" ? "Нет прав чтения" :
                                      modelData.state === "partial" ? "Часть данных" : Games.states[modelData.state],
                                      modelData.prices != null ? "Цен в желаемом " + modelData.prices : "",
                                      modelData.sales != null ? "Со скидкой " + modelData.sales : "",
                                      Games.reasons[modelData.reason], modelData.observed_at ? Games.stamp(modelData.observed_at) : "",
                                      modelData.retry_at ? "Повтор после " + Games.stamp(modelData.retry_at) : ""].filter(Boolean).join(" · ")
                    }
                }
                DotSteamAccess {
                    Layout.fillWidth: true
                    visible: daily.steamStatus.rows?.some(row => row.state === "permission_denied") ?? false
                }
                Repeater {
                    model: daily.steamEvent?.offers || []
                    Flow {
                        id: offer
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 12
                        Txt { text: offer.modelData.title; strong: true }
                        Txt { visible: !!text; text: offer.modelData.original || ""; color: Theme.muted; font.strikeout: true }
                        Txt { text: offer.modelData.current; color: Theme.green; strong: true }
                        Badge { visible: !!offer.modelData.discount; text: "−" + (offer.modelData.discount || "") + " %"; ink: Theme.green }
                        Txt { visible: !!text; color: Theme.muted; text: offer.modelData.expires * 1000 > daily.clock.getTime() ? "≈ " + offer.modelData.estimate : "" }
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    MarvinButton { text: "Открыть Steam"; onClicked: shell.go("modules", "steam") }
                    MarvinButton { text: "Мониторинг"; onClicked: { shell.dotTab = 0; shell.go("modules", "dot") } }
                    MarvinButton { text: "Инициатива Dot"; onClicked: { shell.dotTab = 4; shell.go("modules", "dot") } }
                    MarvinButton { text: "К категориям"; variant: "link"; onClicked: { daily.selectedCategory = ""; shell.scrollBriefingTo(daily.wide ? articles : categoryGrid) } }
                }
            }
            Card {
                id: missing
                visible: daily.selectedCategory !== "" && daily.selectedCategory !== "steam" && !daily.cards.some(c => c.category === daily.selectedCategory)
                Layout.fillWidth: true
                Txt { strong: true; size: 22; text: Categories.label(daily.selectedCategory) || "" }
                Txt { Layout.fillWidth: true; text: "В этой публикации нет наблюдений из выбранной категории." }
                MarvinButton { text: "К категориям"; variant: "link"; onClicked: shell.scrollBriefingTo(daily.wide ? articles : categoryGrid) }
            }
            Card {
                visible: !daily.cards.length && daily.selectedCategory !== "steam"
                Layout.fillWidth: true
                Glyph {
                    symbol: shell.waitingBriefing ? "timer" : "book-open"
                    color: Theme.blue
                    implicitWidth: 30
                    implicitHeight: 30
                }
                Txt {
                    text: panel.dotReadFailed ? "Сведения не получены" : shell.waitingBriefing ? "Ожидание свежих сведений" : "Пока нечего показать"
                    strong: true
                    size: 22
                    Layout.fillWidth: true
                }
                Txt {
                    text: shell.waitingBriefing ? "Можно перейти к обзору. Поздняя публикация будет доступна из центра управления." : !daily.shown.length ? "В настройках брифинга выключены все категории." : "Когда в выбранных категориях появятся сведения, здесь будут заголовки и время наблюдения."
                    color: Theme.muted
                    Layout.fillWidth: true
                }
                DotSync {
                    visible: shell.waitingBriefing && !daily.wide
                    showMark: false
                    phase: "waiting"
                    compact: true
                    Layout.preferredWidth: 80
                    Layout.preferredHeight: 40
                }
            }
            Card {
                visible: !!daily.history.length
                Layout.fillWidth: true
                RowLayout {
                    Glyph {
                        symbol: "clock-counter-clockwise"
                        color: Theme.blue
                    }
                    Txt {
                        text: "История брифингов"
                        size: 19
                        strong: true
                        Layout.fillWidth: true
                    }
                }
                Repeater {
                    model: daily.allHistory ? daily.history : daily.history.slice(0, 3)
                    SettingRow {
                        required property var modelData
                        Layout.fillWidth: true
                        title: Categories.stamp(modelData.received)
                        description: daily.report.briefing_id === modelData.id ? "Открытая публикация" : ""
                        MarvinButton {
                            text: "Открыть"
                            glyph: "caret-right"
                            enabled: daily.report.briefing_id !== modelData.id
                            onClicked: {
                                shell.selectedBriefing = modelData.id;
                                panel.dotAction("read", modelData.id, {});
                            }
                        }
                    }
                }
                MarvinButton {
                    visible: daily.history.length > 3
                    text: daily.allHistory ? "Свернуть историю" : "Все публикации (" + daily.history.length + ")"
                    onClicked: daily.allHistory = !daily.allHistory
                }
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            id: categoryGrid
            transform: Translate {
                y: {
                    if (!daily.wide || shell.dotPassage.moving || categoryGrid.height + 36 >= shell.briefingScroll.height)
                        return 0;
                    const offset = shell.briefingScroll.contentY;
                    const top = categoryGrid.parent.mapToItem(shell.briefingScroll.contentItem, 0, categoryGrid.y).y;
                    return Math.max(0, Math.min(articles.height + shell.briefingTail - categoryGrid.height, offset - top + 18));
                }
            }
            Layout.row: 0
            Layout.column: daily.wide ? 1 : 0
            Layout.preferredWidth: 545
            Layout.alignment: Qt.AlignTop
            Layout.maximumHeight: implicitHeight
            spacing: 12
            Txt {
                text: "Категории"
                size: 22
                strong: true
            }
            GridLayout {
                Layout.fillWidth: true
                columns: width >= 345 ? 2 : 1
                columnSpacing: 10
                rowSpacing: 10
                uniformCellWidths: true
                Layout.maximumHeight: implicitHeight
                Repeater {
                    model: daily.shown
                    DotSourceTile {
                        id: sourceTile
                        required property string modelData
                        Layout.fillWidth: true

                        required property int index
                        opacity: daily.revealAt(.71 + Math.min(index,6) * .022,.85 + Math.min(index,6) * .022)
                        transform: Translate { y: 16 * (1 - sourceTile.opacity) }
                        category: modelData
                        steamStatus: daily.steamStatus
                        entry: daily.cards.find(c => c.category === modelData) || null
                        selected: daily.selectedCategory === category
                        onActivated: daily.selectCategory(modelData)
                        clock: daily.clock
                    }
                }
            }
            Txt {
                visible: !daily.shown.length
                text: "Категории не выбраны"
                color: Theme.muted
            }
            MarvinButton {
                text: "Мониторинг"
                glyph: "pulse"
                onClicked: shell.go("modules", "dot")
            }
        }
    }
}
