import QtQuick
import QtQuick.Layouts

Card {
    id: box
    required property var controller
    readonly property var snapshot: controller.snapshot
    readonly property var setup: snapshot.setup || ({})
    readonly property bool active: ["signing_in", "downloading", "unpacking", "reading"].includes(setup.state)
    readonly property bool maySend: panel.grants.some(g => g.name === "codex" && g.enabled)
    readonly property bool fileAccess: panel.grants.some(g => g.name === "system_file_read" && g.enabled)
    readonly property bool hasDotRules: panel.grants.some(g => g.name === "dot_delegate")
    readonly property bool repeatable: !!setup.test_task && controller.focusId === setup.test_task &&
        ["failed", "succeeded", "interrupted", "expired", "cancelled", "needs_review"].includes(controller.resultState)
    readonly property bool needsInstall: ["codex_missing", "codex_version", "codex_installation"].includes(snapshot.reason)
    readonly property string progressLabel: {
        if (setup.state === "downloading") return "Загрузка Codex" + (setup.total ? " · " + Math.floor(100 * setup.bytes / setup.total) + "%" : "…");
        if (setup.state === "unpacking") return "Проверяем и устанавливаем компоненты…";
        if (setup.state === "signing_in") return "Ожидаем вход в браузере…";
        if (setup.state === "reading") return "Ожидаем разрешения на просмотр файла…";
        if (setup.state === "error") return setup.message || "Не удалось завершить настройку.";
        return "";
    }
    property bool openRequested: false
    onSetupChanged: {
        if (openRequested && setup.login_pending && !panel.action) {
            openRequested = false;
            act("open_login");
        }
    }
    Component.onDestruction: if (setup.state === "signing_in") panel.setupCodex("cancel", "")
    function act(action, value) { panel.setupCodex(action, value || "") }
    Connections {
        target: panel
        function onCodexSetupTask(id) { box.controller.openTask(id); box.controller.load() }
    }
    Txt { Layout.fillWidth: true; text: "Подключение Codex"; strong: true; size: 20 }
    Txt { Layout.fillWidth: true; color: Theme.muted; text: !controller.enabledModule ? "Включите модуль, чтобы найти Codex на этом ПК." :
        box.needsInstall ? "Нужна совместимая версия клиента для Marvin." :
        box.snapshot.auth === "chatgpt" ? "Вход через ChatGPT подтверждён." :
        box.snapshot.reason === "codex_login" ? "Войдите в свой аккаунт через браузер." : box.controller.connection.label || "Проверяем клиент…" }
    Flow {
        Layout.fillWidth: true; spacing: 8; enabled: !panel.action
        MarvinButton { text: "Включить Codex"; visible: !controller.enabledModule; onClicked: panel.module("codex", true) }
        MarvinButton { text: "Установить для Marvin"; visible: controller.enabledModule && box.needsInstall && !box.active; onClicked: box.act("install") }
        MarvinButton { text: "Войти через ChatGPT"; visible: controller.enabledModule && box.snapshot.reason === "codex_login" && !box.active; onClicked: { box.openRequested = true; box.act("login") } }
        MarvinButton { text: "Открыть страницу входа"; visible: !!box.setup.login_pending; onClicked: box.act("open_login") }
        MarvinButton { text: "Отменить"; visible: box.active; onClicked: box.act("cancel") }
    }
    Notice { Layout.fillWidth: true; visible: !!box.progressLabel; message: box.progressLabel; warning: box.setup.state === "error" }
    Disclosure {
        Layout.fillWidth: true; visible: controller.enabledModule; title: "Проверочная задача"
        Txt { Layout.fillWidth: true; text: "Codex получит только вопрос «Сколько букв в слове Марвин?». Отправка расходует лимит аккаунта." }
        MarvinButton { visible: !box.maySend; text: "Разрешить задачи на сеанс"; onClicked: panel.grantPolicy("codex", "session") }
        MarvinButton { text: box.setup.test_sent ? "Показать проверочную задачу" : "Отправить тест"; enabled: !panel.action && (!!box.setup.test_task || (box.maySend && !!box.snapshot.ready && !box.active)); onClicked: box.setup.test_task ? box.controller.openTask(box.setup.test_task) : box.act("test") }
        MarvinButton { visible: box.repeatable; text: "Отправить новый тест"; enabled: box.maySend && !!box.snapshot.ready && !panel.action && !box.active; onClicked: box.act("repeat_test", box.setup.test_task) }
    }
    Disclosure {
        Layout.fillWidth: true; visible: controller.enabledModule; title: "Проекты и рабочие папки"
        Txt { Layout.fillWidth: true; text: "Выберите рабочую папку проекта. Передача фрагмента требует отдельного согласия." }
        Choice {
            Layout.fillWidth: true; visible: count > 0; model: box.setup.projects || []
            currentIndex: (box.setup.projects || []).indexOf(box.setup.project)
            onActivated: i => box.act("select", model[i])
        }
        Flow {
            Layout.fillWidth: true; spacing: 8; enabled: !panel.action && !box.active
            MarvinButton { text: "Добавить папку"; onClicked: box.act("browse") }
            MarvinButton { text: "Убрать из списка"; visible: !!box.setup.project; onClicked: box.act("remove", box.setup.project) }
            MarvinButton { text: "Выбрать текстовый файл"; visible: !!box.setup.project && box.fileAccess; onClicked: box.act("file", box.setup.project) }
        }
        Txt { Layout.fillWidth: true; visible: !!box.setup.project && !box.fileAccess; color: Theme.muted; text: "Фрагменты доступны при наличии разрешения System на чтение файлов выбранной области." }
        Txt { Layout.fillWidth: true; visible: !!box.setup.preview; text: "Текст для отправки в OpenAI Codex"; strong: true }
        Txt { Layout.fillWidth: true; visible: !!box.setup.preview; text: box.setup.preview || "" }
        Flow {
            visible: !!box.setup.preview; Layout.fillWidth: true; spacing: 8
            MarvinButton { text: "Передать этот текст"; enabled: box.maySend && !panel.action && !!box.snapshot.ready; onClicked: box.act("send", box.setup.preview_id) }
            MarvinButton { text: "Отказаться"; onClicked: box.act("discard") }
        }
    }
    Disclosure {
        Layout.fillWidth: true; title: "Задачи из Dot"
        Txt { Layout.fillWidth: true; text: box.hasDotRules ? "Разрешённые события, получателя и лимиты можно выбрать в настройках Dot." : "Событийное делегирование недоступно в этой версии." }
        MarvinButton { visible: box.hasDotRules; text: "Открыть правила Dot"; onClicked: { shell.dotTab = 4; shell.initiativeSection = 2; shell.go("modules", "dot"); } }
    }
}
