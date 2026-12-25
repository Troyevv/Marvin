import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import QtQuick.Window
import "."

ApplicationWindow {
    id: shell
    objectName: "controlCenter"
    title: Theme.profile.toUpperCase() + " · Центр управления"
    visible: false
    WhatsNew { id: updateNews; window: shell }
    function showUpdateResult() { updateNews.open() }
    property bool returnedFromUpdate: false
    RestartUpdate { window: shell }
    FileTransfer { id: files; zoom: shell.zoom }
    DotConsent { id: dotConsent; window: shell }
    readonly property real captionHeight: 51
    readonly property real captionButtonWidth: 45
    flags: Qt.platform.os === "windows"
           ? Qt.Window | Qt.CustomizeWindowHint | Qt.ExpandedClientAreaHint | Qt.NoTitleBarBackgroundHint
           : Qt.Window | Qt.FramelessWindowHint | Qt.WindowMinMaxButtonsHint
    topPadding: 0
    bottomPadding: 0
    leftPadding: 0
    rightPadding: 0
    width: Math.min(1272, Screen.desktopAvailableWidth)
    height: Math.min(920, Screen.desktopAvailableHeight)
    minimumWidth: Math.min(470, Screen.desktopAvailableWidth)
    minimumHeight: Math.min(350, Screen.desktopAvailableHeight)
    color: Theme.bg
    font.family: Theme.family
    palette.window: Theme.surface
    palette.base: Theme.bg
    palette.text: Theme.text
    palette.button: Theme.raised
    palette.buttonText: Theme.text
    palette.highlight: Theme.highlight
    palette.windowText: Theme.text
    property bool booting: false
    property bool firstExposure: true
    property real landing: 0
    readonly property alias flightLayer: flight
    readonly property var openingArt: opening.item
    NumberAnimation {
        id: dock
        objectName: "startupLanding"
        target: shell; property: "landing"; from: 0; to: 1
        duration: 1120; easing.type: Easing.BezierSpline
        easing.bezierCurve: [0.34, 0, 0.13, 1, 1, 1]
        onFinished: shell.finishStartup()
    }
    function firstOpen() {
        if (!firstExposure) return;
        landing = 0;
        booting = panel.preferences.animations && page === "overview";
        firstExposure = false;
        if (!booting) afterStartup();
    }
    Shortcut {
        sequence: "Escape"; context: Qt.WindowShortcut
        enabled: shell.booting && shell.active
        onActivated: shell.finishStartup()
    }
    Shortcut {
        sequence: "Escape"; context: Qt.WindowShortcut
        enabled: passage.moving && shell.page === "overview" && shell.active
        onActivated: passage.travel(false,false)
    }
    property bool checkBriefing: false
    property bool waitingBriefing: false
    property string selectedBriefing: ""
    property string lateAfter: ""
    function afterStartup() {
        if (!visible || visibility === Window.Minimized) return;
        if (page === "briefing") switchPage("overview");
        checkBriefing = true;
        selectedBriefing = "";
        panel.dotAction("read", "", {});
        startupDeadline.restart();
    }
    function finishWaiting() {
        if (page !== "briefing") return;
        waitingBriefing = false;
        waitDeadline.stop();
        if (panel.dot.report) {
            if (Date.parse(panel.dot.report.valid_until) < Date.now()) lateAfter = new Date().toISOString();
            panel.dotAction("seen", panel.dot.report.briefing_id, {});
        } else {
            lateAfter = new Date().toISOString();
            panel.dotAction("seen", "", {});
            switchPage("overview");
        }
    }
    readonly property var dotModule: modules.find(m => m.name === "dot")
    readonly property bool dotEnabled: dotModule ? dotModule.state === "running" : panel.dot.enabled === true
    readonly property bool unreadBriefing: !!panel.dot.history?.[0]?.id && panel.dot.history[0].id !== panel.dot.shown?.id
    readonly property string dotActivity: {
        if (panel.dotReadFailed || ["degraded", "failed", "unavailable"].includes(dotModule?.state)) return "error";
        if (!dotEnabled) return dotModule || panel.dot.enabled === false ? "disabled" : "error";
        if (waitingBriefing) return "waiting";
        if (unreadBriefing && page === "overview") return "unread";
        const state = panel.dot.requests?.[0]?.state;
        if (["failed", "expired", "interrupted"].includes(state)) return "error";
        return ["pending", "sent", "running", "answered"].includes(state) ? state : "idle";
    }
    readonly property alias briefingScroll: scroller
    property bool initiativePendingOnly: false
    property int initiativeSection: 0
    property int listFilter: 0
    property int dotTab: 0
    property real briefingTail: 0
    function scrollBriefingTo(item, section) {
        if (!item || passage.moving) return;
        categoryScroll.stop();
        scroller.cancelFlick();
        const y = item.mapToItem(scroller.contentItem, 0, 0).y - 18;
        // Leave just enough reading room for even the last short story to reach its anchor.
        const naturalEnd = content.implicitHeight + 2 * content.y - scroller.height;
        const dest = Math.max(0, section ? y : Math.min(naturalEnd, y));
        categoryScroll.finalTail = section ? Math.max(0, dest - naturalEnd) : 0;
        briefingTail = Math.max(briefingTail, categoryScroll.finalTail);
        if (Theme.motion(item, true) && Math.abs(scroller.contentY - dest) > 2) {
            categoryScroll.from = scroller.contentY;
            categoryScroll.to = dest;
            categoryScroll.start();
        } else {
            scroller.contentY = dest;
            briefingTail = categoryScroll.finalTail;
        }
    }
    NumberAnimation {
        id: categoryScroll
        property real finalTail: 0
        onFinished: shell.briefingTail = finalTail
        target: scroller; property: "contentY"; duration: 370; easing.type: Easing.InOutCubic
    }
    readonly property real pageViewportWidth: Math.max(0, Math.min(scroller.width, width / zoom) - 2 * content.x)
    readonly property alias dotPassage: passage
    function readLatestBriefing() {
        selectedBriefing = "";
        lateAfter = "";
        panel.dotAction("read", "", {});
    }
    function acknowledgeLatest() {
        const id = panel.dot.report?.briefing_id;
        if (page === "briefing" && visible && visibility !== Window.Minimized && !waitingBriefing &&
                !selectedBriefing && id && id === panel.dot.history?.[0]?.id && id !== panel.dot.shown?.id)
            panel.dotAction("seen", id, {});
    }
    function openBriefing() {
        if (page === "overview") passage.travel(true, true);
        else {
            go("briefing");
            readLatestBriefing();
        }
    }
    function closeBriefing() {
        if (waitingBriefing) {
            lateAfter = new Date().toISOString();
            panel.dotAction("seen", panel.dot.report?.briefing_id || "", {});
            waitingBriefing = false;
            waitDeadline.stop();
        }
        passage.travel(false, false);
    }
    Timer { id: startupDeadline; interval: 1800; onTriggered: shell.checkBriefing=false }
    Timer { id: waitDeadline; onTriggered: shell.finishWaiting() }
    Timer {
        interval: shell.waitingBriefing ? 600 : 4000; repeat: true
        running: shell.visible && shell.visibility !== Window.Minimized && !shell.booting && (shell.dotEnabled || shell.page === "briefing" || shell.moduleId === "dot" || !!shell.lateAfter)
        onTriggered: panel.dotAction("read", shell.selectedBriefing, {})
    }
    Connections {
        target: panel
        function onDotLoaded(action) {
            if (action !== "read") return;
            const d = panel.dot, p = d.preferences, r = d.report;
            if (shell.checkBriefing) {
                shell.checkBriefing = false;
                startupDeadline.stop();
                const currentDay = Qt.formatDate(new Date(),"yyyy-MM-dd");
                if (!p.briefing || (!d.enabled && !r) ||
                    (p.frequency === "daily" && d.shown.day === currentDay) ||
                    (p.frequency === "new" && (!r || d.shown.id === r.briefing_id))) return;
                shell.go("briefing");
                shell.waitingBriefing = d.enabled && d.state !== "pr_testing" && (!r || Date.parse(r.valid_until) < Date.now()) && p.wait_seconds > 0;
                if (shell.waitingBriefing) {
                    waitDeadline.interval = p.wait_seconds * 1000;
                    waitDeadline.restart();
                } else shell.finishWaiting();
            } else if (shell.waitingBriefing && r && Date.parse(r.valid_until) >= Date.now()) shell.finishWaiting();
            else if (!passage.moving) shell.acknowledgeLatest();
        }
    }
    function finishStartup() {
        if (!booting) return;
        dock.stop();
        landing = 1;
        booting = false;
        afterStartup();
    }
    property string liveSignal: {
        const recent = !viaServer && shell.eventClock - Date.parse(tunnel.last_remote_request || "") < 5000;
        if (["degraded","disconnected"].includes(channel)) return "offline";
        if (panel.errorText || shell.modules.some(m => m.state === "degraded") || recent && tunnel.last_remote_outcome === "failed" || panel.state.pending_operation || recent && tunnel.last_remote_outcome === "permission_denied") return "alert";
        if (panel.answer.id && answerPopup.visible) return "answer";
        if (panel.state.counts?.running ?? shell.working) return "work";
        if (recent && tunnel.last_remote_outcome === "received") return "listen";
        if (recent && tunnel.last_remote_outcome === "succeeded") return "done";
        return "idle";
    }
    property double eventClock: Date.now()
    Timer { interval: 1000; running: shell.visible && shell.visibility !== Window.Minimized && shell.page === "overview"; repeat:true; onTriggered:shell.eventClock=Date.now() }
    onVisibilityChanged: if (booting && (visibility === Window.Hidden || visibility === Window.Minimized)) finishStartup()
    Connections {
        target: panel
        function onPreferencesChanged() { if (!panel.preferences.animations) shell.finishStartup(); }
    }
    Loader {
        id: opening
        objectName: "openingScreen"
        anchors.fill: parent
        z: 1
        active: shell.booting
        // Composite the stationary opening artwork as a single surface. The live
        // overview wave is a sibling, outside this layer.
        layer.enabled: shell.booting && !!item && item.age > item.duration - .32
        opacity: shell.booting ? 1 - shell.landing : 0
        enabled: shell.booting
        sourceComponent: SignalStage {
            mode: "boot"; sharedArtwork: true
            onSkip: shell.finishStartup()
            onFinishedBootChanged: if (finishedBoot && shell.booting) dock.start()
        }
    }
    Item { id: flight; anchors.fill: parent; z: 2 }
    property bool setupChecked: false
    function firstSetup() {
        if (setupChecked || !visible || !panel.state.onboarding) return;
        setupChecked = true;
        if (!viaServer && panel.state.onboarding.auto_open && ["new", "active"].includes(panel.state.onboarding.mode)) go("onboarding");
    }
    onVisibleChanged: firstSetup()
    Connections { target: panel; function onChanged() { shell.firstSetup() } }
    property bool commandHistory: false
    property string page: "overview"
    property var mediaNavigation: null
    property string moduleId: ""
    property int settingsTab: 0
    readonly property var updateState: panel.state.updates || ({})
    readonly property string updateTarget: updateState.enabled ? (updateState.target || updateState.knownTarget || "") : ""
    readonly property real updateCaptionWidth: updateActions.visible ? updateActions.width + 10 : 0
    function showChanges(scope) {
        panel.updateAction("history", scope + "|||0|0")
        go("releaseHistory", scope)
    }
    property int period: 60
    property var modules: panel.state.modules || []
    property var jobs: panel.state.jobs || []
    property var operations: panel.state.operation_activity || []
    property var tunnel: panel.state.tunnel || ({})
    property int activeModules: modules.filter(m => m.state === "running").length
    property int working: panel.state.counts?.active || 0
    readonly property bool viaServer: panel.state.server_connected === true
    readonly property string serverState: panel.state.server_state || "offline"
    readonly property string channel: viaServer
        ? ({offline:"disconnected", unpaired:"disconnected", reconnecting:"retrying"})[serverState] || serverState
        : tunnel.channel || "unknown"
    readonly property string activePhase: viaServer ? channel : (tunnel.phase || channel)
    readonly property bool connected: ["connected", "recent_activity"].includes(channel)
    readonly property string connectionLabel: viaServer ? Theme.serverStatus(serverState) : Theme.channel(activePhase)
    readonly property color connectionInk: connected ? Theme.green : ["disconnected", "degraded"].includes(channel)
                                                       ? Theme.amber : Theme.muted
    property real zoom: panel.preferences.scale / 100
    function go(dest, module, tab) {
        if (dest === "overview" && page === "briefing") { closeBriefing(); return; }
        passage.cancel();
        switchPage(dest,module,tab);
    }
    function switchPage(dest, module, tab) {
        checkBriefing = false;
        waitingBriefing = false;
        waitDeadline.stop();
        selectedBriefing = "";
        dock.stop();
        firstExposure = false;
        booting = false;
        if (dest !== "modules" || module !== "dot") initiativePendingOnly = false;
        if (dest !== page || (module || "") !== moduleId)
            panel.pageChanged(dest);
        listFilter = (dest === "tasks" || dest === "modules") ? tab || 0 : 0;
        moduleId = module || "";
        if (dest === "settings")
            settingsTab = tab || 0;
        commandHistory = dest === "history" && tab === 1;
        if (page === "media" && mainLoader.item) {
            if (dest === page) return;
            mediaNavigation = mainLoader.item.navigation();
        }
        page = dest;
        categoryScroll.stop();
        briefingTail = 0;
        scroller.contentY = 0;
        updateMonitor();
    }
    function updateMonitor() {
        panel.monitor(page === "overview" || (page === "modules" && (moduleId === "system" || !moduleId)), period);
    }
    function inspect(row) {
        if (row.kind === "message")
            panel.messageDetails(row.object_id);
        else if (row.event.startsWith("operation.") || row.event.startsWith("step."))
            panel.operationDetails(row.object_id);
        else if (row.event.startsWith("job."))
            panel.jobDetails(row.object_id);
        else {
            auditDetail.entry = row;
            auditDetail.open();
        }
    }
    onPeriodChanged: updateMonitor()
    onClosing: function (close) {
        close.accepted = false;
        panel.hideCenter();
    }
    Connections {
        target: panel
        function onNavigate(dest) {
            shell.go(dest);
        }
    }
    Item {
        id: frame
        // Lay out and paint under the opaque artwork before the first travelling
        // frame. The artwork's opacity alone reveals the page.
        visible: !shell.firstExposure && (!shell.booting || shell.landing > 0 ||
                 (!!shell.openingArt && shell.openingArt.age > shell.openingArt.duration - .32))
        enabled: !shell.booting
        width: shell.width / shell.zoom
        height: shell.height / shell.zoom
        scale: shell.zoom
        transformOrigin: Item.TopLeft
        ColumnLayout {
            anchors.fill: parent
            spacing: 0
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: shell.captionHeight
                color: Theme.bg
                MouseArea {
                    anchors.fill: parent
                    onPressed: shell.startSystemMove()
                    onDoubleClicked: shell.visibility === Window.Maximized ? shell.showNormal() : shell.showMaximized()
                }
                RowLayout {
                    anchors.left: parent.left
                    anchors.leftMargin: 23
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 8
                    Brand { implicitWidth: 147; implicitHeight: 31; visible: frame.width >= 500 || !files.stateData.enabled && (!shell.updateTarget || frame.width >= 385) }
                }
                Txt {
                    anchors.centerIn: parent
                    text: "Центр управления"
                    size: 13
                    color: Theme.muted
                    visible: frame.width > (files.stateData.enabled ? 860 : 570) && !shell.updateTarget
                }
                Row {
                    anchors.right: parent.right
                    id: updateActions
                    anchors.rightMargin: shell.captionButtonWidth * 3 + 10
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 5
                    MarvinButton {
                        objectName: "fileTransfer"
                        visible: !!files.stateData.enabled
                        glyph: "folder-open"
                        text: frame.width > (shell.updateTarget ? 825 : 580) ? hint : ""
                        hint: files.stateData.waiting ? "Ожидаем приёма" : files.stateData.active ? "Передача · " + files.stateData.percent + "%" :
                              files.offer ? "Принять файл?" : "Отправить файл"
                        onClicked: files.choose()
                    }
                    MarvinButton {
                        visible: !!shell.updateTarget
                        objectName: "updateIndicator"
                        glyph: "package"; selected: true
                        text: frame.width > 790 ? (shell.updateState.current || "") + "  →  " + shell.updateTarget :
                              frame.width > 607 ? shell.updateTarget : ""
                        hint: "Обновление Marvin · " + (shell.updateState.current || "") + " → " + shell.updateTarget
                        Accessible.name: hint
                        onClicked: shell.go("settings", "", 4)
                    }
                    MarvinButton {
                        objectName: "indicatorChanges"
                        glyph: "list-checks"; hint: "Посмотреть изменения"
                        visible: !!shell.updateTarget && frame.width >= 425
                        onClicked: shell.showChanges("offer")
                    }
                }
                Row {
                    anchors.right: parent.right
                    height: parent.height
                    Repeater {
                        model: ["minus", "corners-out", "x"]
                        MarvinButton {
                            required property string modelData
                            required property int index
                            width: shell.captionButtonWidth
                            height: shell.captionHeight
                            glyph: modelData
                            variant: "ghost"
                            hint: ["Свернуть", "Изменить размер окна", "Скрыть центр управления"][index]
                            onClicked: index === 0 ? shell.showMinimized() : index === 2 ? panel.hideCenter() :
                                                                                           shell.visibility
                                                                                           === Window.Maximized
                                                                                           ? shell.showNormal() :
                                                                                             shell.showMaximized()
                        }
                    }
                }
            }
            RowLayout {
                visible: !!panel.prTestLabel
                Layout.fillWidth: true
                Layout.leftMargin: 14
                Layout.rightMargin: 14
                Layout.bottomMargin: 6
                Txt { Layout.fillWidth: true; text: panel.prTestLabel || ""; strong: true; color: Theme.amber }
                MarvinButton {
                    objectName: "reopenPrTesting"
                    text: "Открыть приёмку"
                    variant: "link"
                    onClicked: panel.openPrTesting()
                }
            }
            Rectangle {
                id: commandBar
                objectName: "commandSessionBar"
                readonly property var session: panel.commandSession
                readonly property int seconds: session.seconds || 0
                readonly property string scope: session.via_server ? "Команды через сервер" : "Команды и снимки"
                readonly property string remaining: (seconds >= 3600 ? Math.floor(seconds / 3600) + ":" : "")
                    + String(Math.floor(seconds / 60) % 60).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0")
                readonly property string sessionId: session.id || ""
                readonly property int revision: session.revision ?? -1
                property bool extending: false
                onSessionIdChanged: extending = false
                onRevisionChanged: extending = false
                onExtendingChanged: extensionDuration.currentIndex = 0
                visible: !!session.id
                Layout.fillWidth: true
                Layout.preferredHeight: sessionActions.implicitHeight + 14 + (extending ? extension.implicitHeight + 7 : 0)
                color: Theme.surface
                RowLayout {
                    id: sessionActions
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.margins: 7
                    spacing: 8
                    Glyph {
                        visible: frame.width > 550
                        symbol: "shield-check"
                        color: Theme.amber
                        implicitWidth: 22
                        implicitHeight: 22
                    }
                    Txt {
                        Layout.fillWidth: true
                        strong: true
                        color: Theme.amber
                        text: (frame.width >= 960 ? commandBar.scope + " · " + (commandBar.session.code || "") :
                               (frame.width >= 560 ? commandBar.scope : "Сессия")) + " · " + commandBar.remaining
                    }
                    MarvinButton {
                        objectName: "commandSessionHistory"
                        glyph: "clock-counter-clockwise"
                        text: frame.width >= 800 ? "История команд" : ""
                        hint: "История команд"
                        onClicked: shell.go("history", "", 1)
                    }
                    MarvinButton {
                        objectName: "extendCommandSession"
                        text: commandBar.extending ? "Отмена" : "Продлить…"
                        enabled: commandBar.revision >= 0
                        onClicked: commandBar.extending = !commandBar.extending
                    }
                    MarvinButton {
                        objectName: "stopCommandSession"
                        variant: "danger"
                        glyph: "stop-circle"
                        text: frame.width >= 900 ? "Отозвать доступ" : "Отозвать"
                        hint: commandBar.session.via_server ? "Остановить команды через сервер" : "Остановить команды и отозвать автоматический доступ к снимкам"
                        onClicked: panel.stopCommandSession()
                    }
                }
                RowLayout {
                    id: extension
                    visible: commandBar.extending
                    anchors.top: sessionActions.bottom
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.margins: 7
                    spacing: 8
                    Txt {
                        Layout.fillWidth: true
                        text: commandBar.session.via_server ? "Команды через сервер" :
                              frame.width >= 820 ? "Команды и снимки для всех приложений и чатов туннеля" : "Команды и снимки"
                        color: Theme.muted
                        size: 14
                    }
                    CommandDuration {
                        id: extensionDuration
                        objectName: "commandExtensionDuration"
                    }
                    MarvinButton {
                        objectName: "confirmCommandExtension"
                        text: "Добавить " + extensionDuration.currentText
                        property string pressedId: ""
                        property int pressedRevision: -1
                        property int pressedMinutes: 0
                        onPressed: {
                            pressedId = commandBar.sessionId
                            pressedRevision = commandBar.revision
                            pressedMinutes = extensionDuration.minutes
                        }
                        onClicked: {
                            if (commandBar.extending && pressedMinutes === extensionDuration.minutes)
                                panel.extendCommandSession(pressedId, pressedRevision, pressedMinutes)
                            commandBar.extending = false
                        }
                    }
                }
            }
            Item {
                id: workspace
                Layout.fillWidth:true; Layout.fillHeight:true
                readonly property bool rail: width >= 1090
                Rectangle {
                    id: nav
                    color: Theme.surface
                    width: workspace.rail ? 180 : workspace.width
                    height: workspace.rail ? workspace.height : 52
                    Grid {
                        id: navItems
                        x: workspace.rail ? 10 : 6; y: workspace.rail ? 18 : 4
                        columns: workspace.rail ? 1 : 6; spacing:workspace.rail ? 6 : 2
                        Repeater {
                            model: [["overview","Обзор","squares-four"],["modules","Модули","cube"],["tasks","Задачи","stack"],["history","История","clock-counter-clockwise"],["settings","Настройки","gear-six"],["media","Медиа","media"]]
                            MarvinButton {
                                id: link
                                required property var modelData
                                objectName:"nav-"+modelData[0]
                                width: workspace.rail ? nav.width-20 : implicitWidth
                                height:43
                                text: frame.width<755 ? "" : modelData[1]
                                glyph: modelData[2]; hint:modelData[1]
                                selected:(shell.page === "releaseHistory" ? "settings" : shell.page) === modelData[0]; variant:"ghost"
                                ink:selected ? Theme.blue : Theme.muted
                                readonly property bool offer: modelData[0] === "settings" && !!shell.updateTarget
                                Accessible.name: hint + (offer ? ", доступно обновление " + shell.updateTarget : "")
                                onClicked: offer ? shell.go("settings", "", 4) : shell.go(modelData[0])
                                Rectangle {
                                    objectName: link.offer ? "settingsUpdateDot" : ""
                                    visible: link.offer
                                    anchors.right: parent.right; anchors.rightMargin: 5; y: 5
                                    width: 8; height: 8; radius: 4; color: Theme.blue
                                }
                                contentItem: RowLayout {
                                    spacing:10
                                    Glyph { symbol:link.glyph;color:link.ink;implicitWidth:18;implicitHeight:18 }
                                    Txt { visible:!!link.text;text:link.text;size:15;strong:link.selected;color:link.ink }
                                    Item { visible:workspace.rail; Layout.fillWidth:true }
                                }
                                Rectangle {
                                    x:workspace.rail ? 0 : 4; y:workspace.rail ? 8 : parent.height-2
                                    width:workspace.rail ? 3 : parent.width-8; height:workspace.rail ? parent.height-16 : 2
                                    radius:2;color:Theme.blue;opacity:link.selected ? 1 : 0
                                    Behavior on opacity {NumberAnimation{duration:Theme.motion(link);easing.type:Theme.easing}}
                                }
                            }
                        }
                    }
                    Grid {
                        anchors.right:parent.right; anchors.rightMargin:workspace.rail ? 10 : 6
                        anchors.bottom:parent.bottom;anchors.bottomMargin:workspace.rail ? 16 : 5
                        columns:workspace.rail ? 1 : 2;spacing:5
                        MarvinButton {
                            visible:workspace.rail || frame.width>975
                            width:workspace.rail ? nav.width-20 : implicitWidth
                            objectName: "activeConnectionStatus"
                            text:shell.activePhase === "unconfigured" ? "Настроить связь" : shell.connectionLabel
                            hint:shell.connectionLabel;typeSize:13;glyph:"plug";variant:"ghost";ink:shell.connectionInk
                            onClicked:shell.go("settings")
                        }
                        MarvinButton {
                            width:workspace.rail ? nav.width-20 : implicitWidth
                            glyph:"stop-circle"; text:workspace.rail ? "Отозвать доступ" : frame.width<585 ? "" : "Стоп"
                            typeSize:13;ink:Theme.danger;variant:"ghost";hint:"Немедленно отключить удалённый доступ"
                            onClicked:panel.stopAccess()
                        }
                    }
                    Rectangle {
                        anchors.bottom:parent.bottom; anchors.right:parent.right
                        width:workspace.rail ? 1 : parent.width;height:workspace.rail ? parent.height : 1;color:Theme.border
                    }
                }
            Flickable {
                id: scroller
                onMovementStarted: categoryScroll.stop()
                objectName: "pageScroll"
                readonly property real pageBottomInset: content.y
                x: workspace.rail ? nav.width : 0
                y: workspace.rail ? 0 : nav.height
                width: workspace.width-x
                height: workspace.height-y
                clip: true
                contentWidth: width
                contentHeight: content.implicitHeight + 2 * content.y + (shell.page === "briefing" ? Math.min(height, shell.briefingTail) : 0)
                interactive: !passage.moving
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: MarvinScrollBar {}
                ColumnLayout {
                    id: content
                    x: frame.width < 700 ? 17 : frame.width < 1150 ? 23 : 32
                    y: frame.width < 700 ? 23 : frame.width < 1150 ? 25 : 30
                    width: scroller.width - 2 * x
                    spacing: 18
                    RowLayout {
                        visible: shell.checkBriefing
                        DotSync { phase:"reading"; compact:true; Layout.preferredWidth:48; Layout.preferredHeight:38 }
                        Txt { text: "Чтение настроек и сохранённого брифинга…"; color: Theme.muted }
                    }
                    Notice {
                        Layout.fillWidth: true
                        visible: !!dotConsent.notice
                        message: dotConsent.notice
                        MarvinButton {
                            text: "Закрыть"
                            variant: "link"
                            onClicked: dotConsent.notice = ""
                        }
                    }
                    Notice {
                        Layout.fillWidth: true
                        visible: !!panel.errorText
                        warning: true
                        message: panel.errorText
                        MarvinButton {
                            text: "Закрыть"
                            variant: "link"
                            onClicked: panel.clearError()
                        }
                    }
                    Item {
                        id: pageArea
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        Layout.maximumWidth: shell.pageViewportWidth
                        Layout.preferredHeight: pageView.currentItem?.implicitHeight || 0
                        Item {
                            id: aperture
                            readonly property real amount: passage.aperture
                            width: pageArea.width * amount
                            height: amount >= 1 ? pageArea.height : Math.min(scroller.height, pageArea.height) * amount
                            x: (pageArea.width - width) / 2
                            y: amount >= 1 ? 0 : Math.max(0, scroller.contentY - content.y) + (Math.min(scroller.height, pageArea.height) - height) / 2
                            clip: passage.moving && amount < 1
                            Item {
                                id: pageView
                                readonly property var currentItem: shell.page === "overview" ? overviewPage.item : mainLoader.item
                                width: pageArea.width
                                height: pageArea.height
                                x: -aperture.x; y: -aperture.y
                                function enter() {
                                    panel.loaderReady();
                                    if (!passage.moving && Theme.motion(pageView,true)) pageEnter.restart();
                                }
                                transform: Translate { id: pageOffset }
                                ParallelAnimation {
                                    id: pageEnter
                                    NumberAnimation { target: pageView; property:"opacity"; from:.35; to:1; duration:Theme.motion(pageView,true); easing.type: Theme.easing }
                                    NumberAnimation { target:pageOffset; property:"y";from:14;to:0;duration:Theme.motion(pageView,true);easing.type:Theme.easing }
                                }
                                Loader {
                                    id: overviewPage
                                    asynchronous: true
                                    width: parent.width
                                    // Keep the landing page and its navigation context;
                                    // hidden controls already suspend their motion.
                                    // Incubate offscreen; only the complete tree participates
                                    // in the first rendered page layout.
                                    visible: shell.page === "overview" && status === Loader.Ready
                                    source: "Overview.qml"
                                    onLoaded: if (visible) pageView.enter()
                                }
                                Loader {
                                    id: mainLoader
                                    // Compile off-thread and incubate between frames instead
                                    // of constructing the entire page in the input handler.
                                    asynchronous: true
                                    // Loader parents visual children before publishing item.
                                    // Do not render those partially incubated cards.
                                    visible: status === Loader.Ready
                                    width: parent.width
                                    onLoaded: {
                                        if (shell.page === "media") item.entered();
                                        pageView.enter();
                                    }
                                    source: ({
                                        overview: "",
                                        media: "MediaPage.qml",
                                        briefing: "DailyBriefing.qml",
                                        modules: shell.moduleId === "gaming" ? "GamingPage.qml" : shell.moduleId === "dot" ? "DotMonitor.qml" : shell.moduleId === "steam" ? "SteamPage.qml" : shell.moduleId ? "ModuleDetail.qml" : "Catalog.qml",
                                        tasks: "Tasks.qml",
                                        history: "History.qml",
                                        onboarding: "OnboardingPage.qml",
                                        releaseHistory: "ReleaseHistory.qml",
                                        settings: "SettingsPage.qml"
                                    })[shell.page]
                                }
                            }
                            Image {
                                anchors.fill: parent
                                visible: passage.moving && aperture.amount < 1
                                source: Theme.warm ? "icons/dot-iris-covas.svg" : "icons/dot-iris-marvin.svg"
                                sourceSize: Qt.size(256,256)
                                opacity: Math.min(1, (1 - aperture.amount) * 4)
                            }
                        }
                    }
                }
            }
            DotPassage {
                id: passage
                objectName: "dotPassage"
                anchors.fill: scroller
                visible: frame.visible && !shell.booting
                berth: pageView.currentItem?.dotBerth || null
                activity: shell.dotActivity
                canOpen: shell.dotEnabled || !!panel.dot.report || panel.dotReadFailed
                page: shell.page
                onNavigate: destination => shell.switchPage(destination)
                onReadLatest: shell.readLatestBriefing()
                onDisplayed: shell.acknowledgeLatest()
            }
            }
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 43
                color: Theme.bg
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 22
                    anchors.rightMargin: 14
                    spacing: 12
                    Rectangle {
                        width: 6
                        height: 6
                        radius: 3
                        color: panel.state.pid ? Theme.green : Theme.amber
                    }
                    Txt {
                        text: panel.state.pid ? "Сервис работает" : "Запуск сервиса…"
                        color: Theme.muted
                        size: 13
                    }
                    Txt {
                        text: "│   Локальный профиль"
                        color: Theme.muted
                        size: 13
                    }
                    Item {
                        Layout.fillWidth: true
                    }
                    MarvinButton {
                        glyph: "tray"
                        objectName: "openLocalMenu"
                        hint: "Меню Marvin"
                        variant: "ghost"
                        onClicked: localMenu.open()
                    }
                }
                Menu {
                    id: localMenu
                    objectName: "localActions"
                    width: Math.min(310, frame.width - 16)
                    padding: 6
                    background: Rectangle { color: Theme.surface; radius: 9; border.color: Theme.border }
                    component LocalAction: MenuItem {
                        id: action
                        implicitHeight: 41
                        leftPadding: 12
                        rightPadding: 12
                        contentItem: Txt {
                            text: action.text
                            size: 15
                            color: action.enabled ? Theme.text : Theme.muted
                            opacity: action.enabled ? 1 : 0.7
                            verticalAlignment: Text.AlignVCenter
                        }
                        background: Rectangle {
                            radius: 6
                            color: action.highlighted ? Theme.raised : "transparent"
                            border.color: action.visualFocus ? Theme.blue : "transparent"
                        }
                    }
                    x: parent.width - width - 8
                    y: -height
                    LocalAction {
                        text: "Скрыть центр управления"
                        onTriggered: panel.hideCenter()
                    }
                    LocalAction {
                        text: "Приостановить ввод · нет сеанса"
                        enabled: false
                    }
                    LocalAction {
                        text: "Отключить удалённый доступ"
                        onTriggered: panel.stopAccess()
                    }
                    LocalAction {
                        text: "Завершить приложение"
                        onTriggered: panel.quitRuntime()
                    }
                }
            }
        }
    }
    Repeater {
        model: [Qt.LeftEdge, Qt.RightEdge, Qt.TopEdge, Qt.BottomEdge, Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge
            | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge, Qt.RightEdge | Qt.BottomEdge]
        MouseArea {
            required property int modelData
            width: (modelData & (Qt.LeftEdge | Qt.RightEdge)) ? 5 : shell.width - 10
            height: (modelData & (Qt.TopEdge | Qt.BottomEdge)) ? 5 : shell.height - 10
            x: modelData & Qt.RightEdge ? shell.width - width : modelData & Qt.LeftEdge ? 0 : 5
            y: modelData & Qt.BottomEdge ? shell.height - height : modelData & Qt.TopEdge ? 0 : 5
            cursorShape: width === 5 && height === 5 ? Qt.SizeFDiagCursor : width === 5 ? Qt.SizeHorCursor :
                                                                                          Qt.SizeVerCursor
            enabled: shell.visibility !== Window.Maximized
            onPressed: shell.startSystemResize(modelData)
        }
    }
    Popup {
        id: auditDetail
        enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: Theme.motion(frame,true); easing.type: Theme.easing } }
        exit: Transition { NumberAnimation { property: "opacity"; to: 0; duration: Theme.motion(frame); easing.type: Theme.easing } }
        objectName: "auditDetails"
        focus: true
        property var entry: ({})
        anchors.centerIn: parent
        width: Math.min(shell.width - 45, 490)
        modal: true
        padding: 22
        background: Rectangle {
            color: Theme.surface
            radius: 10
            border.color: Theme.border
        }
        contentItem: ColumnLayout {
            spacing: 14
            Txt {
                text: auditDetail.entry.title || ""
                size: 19
                strong: true
            }
            Pair {
                Layout.fillWidth: true
                label: "Объект"
                value: auditDetail.entry.subject || "—"
            }
            Pair {
                Layout.fillWidth: true
                label: "Время"
                value: Theme.stamp(auditDetail.entry.at)
            }
            MarvinButton {
                text: "Закрыть"
                objectName: "closeAuditDetail"
                onClicked: auditDetail.close()
            }
        }
    }
    NoticeWindow {}
    MediaVolume {}
    MediaWindow { objectName:"mediaToast" }
    MediaWindow { objectName:"mediaPlayer"; expanded:true }
    FlightHud {}
    TerminalHud {}
    FlightCommand {}
    readonly property size liveAnswerSize: answerPopup.visible ? Qt.size(answerPopup.presentedWidth, answerPopup.presentedHeight) : Qt.size(0, 0)
    AnswerWindow { id: answerPopup }
    Loader {
        objectName: "decisionLoader"
        active: false
        source: "DecisionWindow.qml"
    }
    Window {
        id: fixtureWindow
        objectName: "probeFixture"
        transientParent: null
        flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint
        property string code: ""
        property string challengeImage: ""
        readonly property bool challengeReady: challenge.status === Image.Ready
        Image {
            id: challenge
            anchors.fill: parent
            cache: false
            source: fixtureWindow.challengeImage
            visible: !!fixtureWindow.challengeImage
        }
        property bool desktopMode: false
        title: desktopMode ? "Desktop · Тестовое окно" : "Marvin R1.1 · Тестовое окно"
        width: 480
        height: 260
        color: Theme.bg
        visible: false
        Column {
            visible: !fixtureWindow.challengeImage
            anchors.centerIn: parent
            spacing: 15
            Txt {
                text: (fixtureWindow.desktopMode ? "Desktop" : "Marvin R1.1") + "  ·  " + fixtureWindow.code
                size: 26
                strong: true
            }
            Row {
                Rectangle { width: 8; height: 16; color: "#fa14ce" }
                Repeater {
                    model: 32
                    Rectangle {
                        required property int index
                        width: 8; height: 16
                        color: ((parseInt(fixtureWindow.code, 16) >>> (31-index)) & 1) ? "white" : "black"
                    }
                }
                Rectangle { width: 8; height: 16; color: "#12e5cf" }
            }
            Txt {
                text: "Проверка передачи пикселей"
                color: Theme.muted
            }
        }
    }
}
