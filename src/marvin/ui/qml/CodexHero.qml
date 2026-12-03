import QtQuick
import QtQuick.Layouts

Rectangle {
    id: hero
    required property var connection
    required property var snapshot
    required property bool moduleOn
    required property string lastState
    readonly property bool waiting: !Object.keys(snapshot).length
    readonly property bool active: !!snapshot.active
    readonly property bool available: !!snapshot.ready
    readonly property bool hasLogin: snapshot.auth === "chatgpt"
    readonly property string phase: !moduleOn ? "off" : connection.checking || active ? "active" : available ? "ready" : "blocked"
    readonly property color ink: Theme.warm ? Theme.blue : Theme.moduleStyle("codex").ink
    readonly property color stateInk: phase === "off" || waiting ? Theme.muted : phase === "blocked" ? Theme.amber : ink
    readonly property string headline: !moduleOn ? "Модуль выключен" : connection.checking ? connection.label : connection.stage === "reconnecting" ? "Переподключение" : waiting ? "Проверка соединения" :
        active ? "Codex обрабатывает запрос" : snapshot.reason === "codex_login" ? "Требуется вход" :
        snapshot.reason === "codex_limits" ? "Лимит исчерпан" :
        snapshot.reason === "codex_transport" ? "Связь с Codex прервана" :
        !available ? "Анализ недоступен" : lastState === "succeeded" ? "Ответ получен" : "Готов к запросу"
    readonly property string summary: !moduleOn ? "Включите Codex переключателем вверху страницы. История задач сохранена." :
        connection.checking ? "Marvin проверяет соединение с OpenAI Codex." :
        connection.stage === "reconnecting" ? "Повторная проверка через " + (connection.retry_in ?? 0) + " с. " + (snapshot.diagnostic || "") :
        active ? (snapshot.partial ? "Ответ поступает частями. Его можно читать по мере получения." : "Задача принята Marvin. Ожидается ответ исполнителя.") :
        snapshot.reason === "codex_limits" ? "Проверьте квоту подписки перед следующим запросом." :
        snapshot.reason === "codex_transport" ? "Повторите проверку подключения перед новой задачей." :
        !available ? snapshot.diagnostic || "Получение состояния App Server…" :
        lastState === "succeeded" ? "Завершённый ответ можно открыть в истории или продолжить его сессию через ChatGPT." :
        "Попросите ChatGPT передать задачу Codex через Marvin."
    implicitHeight: main.implicitHeight + 44
    radius: 12
    border.color: Qt.tint(Theme.border, Qt.rgba(ink.r, ink.g, ink.b, .35))
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Theme.warm ? "#31251c" : "#142a30" }
        GradientStop { position: 1; color: Theme.warm ? "#201b17" : "#111e29" }
    }
    ColumnLayout {
        id: main
        anchors.fill: parent; anchors.margins: 22
        spacing: 15
        RowLayout {
            Layout.fillWidth: true
            ColumnLayout {
                Layout.fillWidth: true; spacing: 8
                RowLayout {
                    spacing: 8
                    Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: hero.stateInk }
                    Txt { text: "OPENAI CODEX  /  КАНАЛ АНАЛИЗА"; size: 12; font.letterSpacing: 1.15; strong: true; color: hero.ink }
                }
                Txt { Layout.fillWidth: true; text: hero.headline; size: hero.width > 620 ? 31 : 24; strong: true }
                Txt { Layout.fillWidth: true; text: hero.summary; color: Theme.muted; size: 15 }
            }
            CodexSignal {
                objectName: "codexActivity"
                visible: hero.width >= 540
                Layout.preferredWidth: Math.min(290, hero.width * .28)
                Layout.preferredHeight: hero.width > 800 ? 122 : 92
                phase: hero.phase; ink: hero.phase === "blocked" ? hero.stateInk : hero.ink
            }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: hero.border.color; opacity: .7 }
        GridLayout {
            Layout.fillWidth: true
            columns: hero.width >= 430 ? 3 : 1
            uniformCellWidths: true; columnSpacing: 10; rowSpacing: 8
            Repeater {
                model: [
                    {label:"App Server", value:hero.snapshot.version ? hero.snapshot.version + (hero.available ? " · готов" : " · обнаружен") : hero.moduleOn ? "Нет сведений" : "Выключен", glyph:"codex-folio"},
                    {label:"Авторизация", value:hero.hasLogin ? "ChatGPT" + (hero.snapshot.plan ? " · " + hero.snapshot.plan : "") : hero.snapshot.auth === "signed_out" ? "Требуется вход" : "Нет сведений", glyph:"key"},
                    {label:"Канал ответа", value:hero.active ? (hero.snapshot.partial ? "Идёт передача" : "Ожидание") : "Нет передачи", glyph:"pulse"}
                ]
                RowLayout {
                    required property var modelData
                    Layout.fillWidth: true; spacing: 8
                    Glyph { symbol: modelData.glyph; color: hero.ink; Layout.preferredWidth: 17; Layout.preferredHeight: 17 }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 3
                        Txt { Layout.fillWidth: true; text: modelData.label; color: Theme.muted; size: 12 }
                        Txt { Layout.fillWidth: true; text: modelData.value; size: 15; strong: true }
                    }
                }
            }
        }
    }
}
