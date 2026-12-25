import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: wizard
    objectName: "onboardingPage"
    spacing: 16
    readonly property var saved: panel.state.settings || ({})
    readonly property var check: panel.state.connection_check || ({})
    readonly property var steps: ["welcome", "account", "key", "connecting", "plugin", "test", "ready"]
    readonly property var groups: ["Этот компьютер", "Подключение", "Плагин", "Проверка"]
    readonly property var groupMap: [0, 1, 1, 1, 2, 3, 3]
    property string step: "welcome"
    onStepChanged: if (step !== "key") key.clear()
    property string completion: ""
    property bool leaving: false
    property bool openingServer: false
    property bool checkedLocally: false
    property bool replacing: false
    property string routeMode: "direct"
    readonly property bool online: shell.connected && !shell.tunnel.error
    readonly property bool readAllowed: panel.grants.some(g => g.name === "read" && g.enabled)
    readonly property bool changing: !!saved.tunnel_id && saved.tunnel_id !== number.text.trim()
    readonly property string prompt: "С помощью Marvin прочитай состояние модулей на этом ПК инструментом marvin_get_status и перечисли работающие модули."
    readonly property var titles: ({
        welcome: "Настроить Marvin", account: "Создайте подключение для этого ПК",
        key: "Подключите свой аккаунт", connecting: "Проверка соединения",
        plugin: "Добавьте Marvin в ChatGPT", test: "Отправьте первый запрос", ready: "Настройка завершена"
    })
    readonly property var hints: ({
        welcome: "Подключите ChatGPT или начните пользоваться Marvin на этом компьютере.",
        account: "В браузере понадобятся ваша организация OpenAI и пространство ChatGPT, где вы будете пользоваться Marvin.",
        key: "Номер определяет подключение. Ключ позволяет этому компьютеру им пользоваться.",
        connecting: "Marvin проверяет программу подключения и связь с OpenAI.",
        plugin: online ? "Marvin готов принимать запросы. Добавьте его в своём пространстве." : "Откройте своё пространство ChatGPT. Для обнаружения инструментов нужно действующее подключение.",
        test: "Убедитесь, что ответ в чате пришёл с этого компьютера.",
        ready: completion === "connected" ? "Вы получили ответ этого Marvin в ChatGPT." : "Можно пользоваться локальными функциями. Подключение доступно в настройках."
    })
    function visit(destination) { panel.setupStep(destination, "visit") }
    function openSite(url) { panel.link(url) }
    function restore() {
        const p = panel.state.onboarding || {};
        step = ["active", "paused"].includes(p.mode) ? (p.step || "welcome") : "welcome";
        number.text = saved.tunnel_id || "";
        routeMode = saved.route?.mode || "direct";
        host.text = saved.route?.host || "127.0.0.1";
        port.text = String(saved.route?.port || 1080);
        if (step === "test") visit("test");
    }
    Component.onCompleted: restore()
    Connections {
        target: panel
        function onSetupMoved(value) {
            if (value.mode === "paused" && wizard.openingServer) { shell.go("settings", "", 0); return; }
            if (value.mode === "paused" && wizard.leaving) { shell.go("overview"); return; }
            wizard.step = value.step;
            wizard.completion = value.mode;
            wizard.checkedLocally = value.local_ready;
            headline.forceActiveFocus();
        }
        function onConnectionChecking() {
            key.clear();
            if (shell.visible) wizard.visit("connecting");
            else panel.setupStep("key", "pause");
        }
    }
    Connections {
        target: shell
        function onVisibleChanged() {
            if (!shell.visible) {
                key.clear();
                if (wizard.step === "connecting") panel.setupStep("key", "pause");
            }
        }
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        Repeater {
            model: wizard.groups
            Rectangle {
                required property int index
                required property string modelData
                readonly property bool current: index === wizard.groupMap[wizard.steps.indexOf(wizard.step)]
                implicitWidth: group.implicitWidth + 18; implicitHeight: 30
                color: current ? Theme.selected : Theme.bg; radius: 6
                border.color: current ? Theme.blue : Theme.border
                Txt { id: group; anchors.centerIn: parent; text: (index+1) + "  " + modelData; size: 13; color: current ? Theme.blue : Theme.muted }
            }
        }
    }
    Heading { id: headline; Layout.fillWidth: true; title: wizard.titles[wizard.step]; subtitle: wizard.hints[wizard.step] }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; spacing: 14
        visible: wizard.step === "welcome"
        Notice { Layout.fillWidth: true; visible: !!message; warning: true; message: panel.state.onboarding?.problem || "" }
        MarvinButton { visible: !!panel.state.onboarding?.problem; text: "Начать шаги заново"; onClicked: panel.setupStep("welcome", "restart") }
        Pair { Layout.fillWidth: true; label: "Система"; value: panel.state.onboarding?.system || "Проверяем…" }
        Notice { Layout.fillWidth: true; visible: !!panel.state.onboarding?.unsupported_windows; warning: true; message: "Для установки компонентов подключения нужна Windows 10 или 11 x64." }
        Pair { Layout.fillWidth: true; label: "Приложение"; value: panel.state.pid ? "Запущено" : "Проверяем…" }
        Pair { Layout.fillWidth: true; label: "Хранилище"; value: panel.state.sqlite ? "Открыто" : "Проверяем…" }
        Pair { Layout.fillWidth: true; label: "Служба подключения"; value: panel.state.mcp === "listening" ? "Готова" : "Проверяем…" }
        Disclosure {
            Layout.fillWidth: true; title: "Дополнительные функции Windows"
            Txt { Layout.fillWidth: true; text: panel.state.helper?.message || "Проверяем компонент…" }
            MarvinButton { visible: !!panel.state.helper?.retry; text: panel.state.helper?.state === "optional" ? "Установить компонент" : "Повторить проверку"; onClicked: panel.retryHelper() }
        }
        Flow {
            Layout.fillWidth: true; spacing: 12
            MarvinButton {
                objectName: "startSetupServer"
                text: "Через Marvin Server"
                glyph: "stack"
                variant: "primary"
                enabled: !panel.action && !!panel.state.settings
                onClicked: { wizard.openingServer = true; panel.setupStep("welcome", "pause") }
            }
            MarvinButton { objectName: "startSetupChat"; visible: !shell.viaServer; text: "Напрямую к ChatGPT"; enabled: !panel.action && !!panel.state.settings && !panel.state.onboarding?.unsupported_windows; onClicked: wizard.visit(wizard.online ? "plugin" : "account") }
            MarvinButton { objectName: "finishSetupLocal"; text: "Пользоваться на этом ПК"; enabled: !panel.action; onClicked: panel.setupStep("ready", "local") }
        }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "account"
        Txt { Layout.fillWidth: true; strong: true; text: "1. Проверьте доступ в ChatGPT" }
        Txt { Layout.fillWidth: true; text: "Откройте плагины в нужном пространстве. В меню «+» найдите Add custom MCP server. Если пункта нет, проверьте аккаунт и разрешения пространства." }
        MarvinButton { text: "Открыть плагины"; glyph: "arrow-square-out"; onClicked: wizard.openSite("https://chatgpt.com/plugins") }
        Txt { Layout.fillWidth: true; strong: true; text: "2. Создайте туннель в OpenAI Platform" }
        SetupGuide { Layout.fillWidth: true; site: "platform.openai.com"; location: "Tunnels · Create tunnel"; rows: [["Name", "Marvin"], ["Workspace", "Ваше пространство ChatGPT"]]; controls: ["Create tunnel"] }
        Txt { Layout.fillWidth: true; text: "Нажмите Create tunnel, укажите имя Marvin. В настройках доступа подключите то пространство ChatGPT, в котором будете создавать плагин. Если уже есть туннель для этого ПК, откройте его. Скопируйте его номер, начинающийся с tunnel_. После создания активация может занять около 30 секунд." }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: "Открыть туннели"; glyph: "arrow-square-out"; onClicked: wizard.openSite("https://platform.openai.com/settings/organization/tunnels") }
            MarvinButton { objectName: "setupHasNumber"; text: "Номер получен"; variant: "primary"; onClicked: wizard.visit("key") }
        }
        Disclosure {
            Layout.fillWidth: true; title: "Нет нужного пункта"
            Txt { Layout.fillWidth: true; text: "Для создания туннеля нужны права Read и Manage в организации OpenAI. Для использования — Read и Use. В Business плагины создают администраторы и владельцы. В Enterprise и Edu это право также может выдать администратор." }
            Txt { Layout.fillWidth: true; text: "В Pro доступно чтение. Для Free, Go и Plus проверьте наличие команды в веб-версии. Если создание недоступно, вернитесь на первый экран и выберите работу на этом ПК." }
            MarvinButton { text: "Показать форму OpenAI с пояснениями"; onClicked: wizard.openSite("https://github.com/openai/tunnel-client/blob/master/docs/permissions.md#creating-a-tunnel") }
            MarvinButton { text: "Условия для моего аккаунта"; onClicked: wizard.openSite("https://help.openai.com/en/articles/12584461") }
        }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "key"
        Entry { id: number; objectName: "setupTunnelNumber"; Layout.fillWidth: true; placeholderText: "Номер подключения · tunnel_…"; Accessible.name: "Номер подключения"; onTextEdited: wizard.replacing = false }
        SetupGuide { Layout.fillWidth: true; site: "platform.openai.com"; location: "API keys · Create new secret key"; rows: [["Permissions", "Restricted"], ["Tunnels", "☑ Read     ☑ Use"]]; controls: ["Create secret key"] }
        Txt { Layout.fillWidth: true; text: "Выберите нужную организацию и проект. Нажмите Create new secret key, укажите имя Marvin и выберите Restricted. В строке Tunnels отметьте Read и Use. Нажмите Create secret key. Скопируйте показанный ключ сюда. Его не нужно отправлять в чат." }
        MarvinButton { text: "Открыть страницу ключей"; onClicked: wizard.openSite("https://platform.openai.com/settings/organization/api-keys") }
        Entry { id: key; objectName: "setupRuntimeKey"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: wizard.saved.tunnel_id && !wizard.changing ? "Оставьте пустым для сохранённого ключа" : "Ключ подключения"; Accessible.name: "Ключ подключения"; maximumLength: 4096 }
        Disclosure {
            Layout.fillWidth: true; title: "Маршрут подключения"
            Choice { model: ["Напрямую", "HTTP-прокси", "SOCKS5"]; currentIndex: ["direct", "http", "socks5"].indexOf(wizard.routeMode); onActivated: i => wizard.routeMode = ["direct", "http", "socks5"][i] }
            Entry { id: host; visible: wizard.routeMode !== "direct"; Layout.fillWidth: true; placeholderText: "Адрес прокси"; Accessible.name: "Адрес прокси" }
            Entry { id: port; visible: wizard.routeMode !== "direct"; placeholderText: "Порт"; Accessible.name: "Порт"; validator: IntValidator { bottom: 1; top: 65535 } }
        }
        CheckBox { visible: wizard.changing; checked: wizard.replacing; onToggled: wizard.replacing = checked; text: "Сменить туннель и отозвать прежние права и привязки Dot" }
        MarvinButton {
            text: "Подключить"; variant: "primary"
            enabled: !panel.action && /^tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}$/.test(number.text.trim()) && (!wizard.changing || wizard.replacing) && (!!key.text || number.text.trim() === wizard.saved.tunnel_id)
            onClicked: panel.connectTunnel({tunnel_id: number.text.trim(), client_path: wizard.saved.tunnel_id ? wizard.saved.client_path : "@marvin",
                connect_at_start: true, route: {mode: wizard.routeMode, host: host.text, port: port.text}}, key.text.trim(), wizard.saved.tunnel_id || "")
        }
        Txt { Layout.fillWidth: true; visible: !!number.text && !/^tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}$/.test(number.text.trim()); color: Theme.amber; text: "Скопируйте номер целиком со страницы туннеля." }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "connecting"
        Pair { Layout.fillWidth: true; label: "Подключение"; value: wizard.check.state === "checking" ? (shell.tunnel.stage || "Проверяем связь…") : shell.connectionLabel }
        Notice { Layout.fillWidth: true; visible: !!message; warning: true; message: wizard.check.message || shell.tunnel.error || "" }
        MarvinButton { visible: wizard.online && !["checking", "error"].includes(wizard.check.state); text: "Добавить плагин"; variant: "primary"; enabled: !panel.action; onClicked: wizard.visit("plugin") }
        MarvinButton { visible: wizard.check.state === "error" || (wizard.check.state !== "checking" && !wizard.online); text: "Проверить параметры"; onClicked: wizard.visit("key") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "plugin"
        SetupGuide { Layout.fillWidth: true; site: "chatgpt.com/plugins"; location: "Plugins  →  +  →  Add custom MCP server"; rows: [["Name", "Marvin"], ["Connection", "Tunnel  ·  ваш туннель"], ["Authentication", "No authentication"]]; controls: ["Create as a plugin"] }
        Txt { Layout.fillWidth: true; text: "Введите имя Marvin, выберите Tunnel и свой номер. В поле авторизации выберите No authentication. Прочитайте предупреждение, выберите I understand and want to continue и нажмите Create as a plugin." }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: "Открыть плагины"; variant: "primary"; onClicked: wizard.openSite("https://chatgpt.com/plugins") }
            MarvinButton { text: "Скопировать имя"; onClicked: panel.copy("Marvin") }
            MarvinButton { text: "Скопировать номер"; enabled: !!wizard.saved.tunnel_id; onClicked: panel.copy(wizard.saved.tunnel_id) }
        }
        Txt { Layout.fillWidth: true; text: "В карточке своего плагина откройте инструменты, найдите marvin_get_status (состояние Marvin) и нажмите Install. Если Marvin уже установлен, переходите к проверке." }
        Disclosure {
            Layout.fillWidth: true; title: "Мой экран выглядит иначе"
            Txt { Layout.fillWidth: true; text: "Если туннеля нет в списке, сверьте пространство в ChatGPT с доступом на странице туннеля. Если список инструментов устарел, откройте управление плагином и выберите Refresh." }
            MarvinButton { text: "Инструкция OpenAI"; onClicked: wizard.openSite("https://developers.openai.com/api/docs/guides/custom-mcp-server") }
        }
        MarvinButton { objectName: "setupPluginInstalled"; text: "Плагин установлен"; enabled: !panel.action; onClicked: wizard.visit("test") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "test"
        SetupGuide { Layout.fillWidth: true; site: "chatgpt.com"; location: "Новый чат"; controls: ["@Marvin", "Отправить запрос"] }
        Txt { Layout.fillWidth: true; text: wizard.readAllowed ? "Чтение состояния разрешено. В новом чате наберите @ и выберите свой Marvin. Вставьте проверочный запрос и отправьте." : "Для проверки разрешите ChatGPT на этот сеанс прочитать состояние ядра и список модулей." }
        MarvinButton { visible: !wizard.readAllowed; text: "Разрешить чтение на сеанс"; onClicked: panel.grantPolicy("read", "session") }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { text: "Скопировать запрос"; enabled: wizard.readAllowed; onClicked: panel.copy(wizard.prompt) }
            MarvinButton { text: "Открыть чат"; onClicked: wizard.openSite("https://chatgpt.com/") }
        }
        Txt { Layout.fillWidth: true; color: Theme.blue; text: shell.tunnel.setup_check === "succeeded" ? "Состояние отправлено. Сверьте ответ в чате." : shell.tunnel.setup_check === "permission_denied" ? "Запрос получен. Разрешите чтение и отправьте запрос ещё раз." : "Ожидаем запрос из вашего чата…" }
        Txt {
            Layout.fillWidth: true; visible: shell.tunnel.setup_check === "succeeded"
            text: "Сейчас работают: " + shell.modules.filter(m => m.state === "running").map(m => m.title || m.name).join(", ")
        }
        MarvinButton { visible: !shell.tunnel.setup_armed; text: "Начать проверку"; onClicked: wizard.visit("test") }
        MarvinButton { text: "Вижу ответ в чате"; variant: "primary"; enabled: shell.tunnel.setup_check === "succeeded" && !panel.action; onClicked: panel.setupStep("ready", "confirm") }
    }
    Card {
        Layout.maximumWidth: 960; Layout.fillWidth: true; visible: wizard.step === "ready"
        Pair { Layout.fillWidth: true; label: "Локальные функции"; value: wizard.checkedLocally ? "Готовы" : "Проверяем…" }
        Pair { Layout.fillWidth: true; label: "ChatGPT"; value: wizard.completion === "connected" ? "Запрос подтверждён" : "Настройка отложена" }
        Pair {
            Layout.fillWidth: true; visible: !!panel.state.onboarding?.last_chat_check
            label: "Последняя проверка из чата"
            value: panel.state.onboarding?.last_chat_check ? new Date(panel.state.onboarding.last_chat_check).toLocaleString(Qt.locale("ru_RU")) : ""
        }
        Txt {
            Layout.fillWidth: true; color: Theme.muted
            text: "Модули, проекты Codex и разрешения можно настроить сейчас или позже."
        }
        Flow {
            Layout.fillWidth: true; spacing: 10
            MarvinButton { objectName: "finishSetup"; text: "Открыть Marvin"; variant: "primary"; onClicked: shell.go("overview") }
            MarvinButton { text: "Модули"; onClicked: shell.go("modules") }
            MarvinButton { text: "Codex"; onClicked: shell.go("modules", "codex") }
            MarvinButton { text: "Разрешения"; onClicked: shell.go("settings", "", 1) }
        }
    }
    Flow {
        Layout.fillWidth: true; spacing: 10; visible: wizard.step !== "ready"; enabled: !panel.action
        MarvinButton { objectName: "setupBack"; visible: wizard.step !== "welcome" && wizard.check.state !== "checking"; text: "Назад"; onClicked: wizard.visit(wizard.steps[wizard.steps.indexOf(wizard.step)-1]) }
        MarvinButton { objectName: "pauseSetup"; text: "Продолжить позже"; variant: "link"; onClicked: { key.clear(); wizard.leaving = true; panel.setupStep(wizard.step, "pause") } }
    }
}
