import QtQuick
import QtQuick.Layouts
import "."

Card {
    id: watch
    required property var snapshot
    property bool edition: false
    property bool connected: true
    readonly property var facts: snapshot.facts || ({})
    readonly property var rows: facts.readings || []
    readonly property var services: rows.filter(r => r.target.length !== 36 && r.target !== "n8n")
    readonly property var peers: rows.filter(r => r.target.length === 36)
    readonly property var n8n: rows.find(r => r.target === "n8n")
    readonly property var log: snapshot.incidents || snapshot.history || []
    readonly property var latest: snapshot.last_report_title || snapshot.report?.title || ""
    readonly property var states: ({active:"Работает", failed:"Сбой", inactive:"Остановлена",
        ready:"Готов", not_ready:"Не готов", not_configured:"Не настроен", unknown:"Нет данных",
        online:"В сети", offline:"Нет связи", planned:"Отключено штатно"})
    readonly property var phases: ({queued:"В очереди", retry:"Повтор доставки", delivered:"Доставлено",
        investigating:"Dot исследует", reported:"Отчёт получен", expired:"Срок истёк",
        resolved:"Завершено", cancelled:"Отменено"})
    readonly property var labels: ({cpu:"Процессор", ram:"Память", disk:"Диск", temperature:"Температура",
        marvin_server:"Marvin Server", marvin_tunnel:"Туннель"})
    property double now: Date.now() / 1000
    readonly property bool stale: edition ? !!snapshot.stale : !connected ||
        (!!facts.observed && (now - facts.observed > 120 || facts.observed > now + 30))
    function stamp(value) { return Qt.formatDateTime(new Date(value * 1000), "dd.MM.yyyy · HH:mm"); }
    function target(key) { return key.length === 36 ? "ПК · " + key.slice(0,8) : labels[key] || key; }
    function metric(key) {
        return facts[key] == null ? "" : labels[key] + " " + Math.round(facts[key]) + (key === "temperature" ? " °C" : " %");
    }
    function count(list, good) {
        return list.filter(r => r.state === good).length + " из " + list.length;
    }
    Timer { running: watch.visible && !watch.edition; interval: 30000; repeat: true; onTriggered: watch.now = Date.now() / 1000 }
    spacing: 10
    pad: 15
    Txt {
        Layout.fillWidth: true
        text: watch.edition ? "Сервер и сервисы" : "Инициатива сервера"
        size: 18
        strong: true
    }
    StatusLabel {
        Layout.fillWidth: true
        visible: !watch.edition
        label: !watch.snapshot.generation ? "Нет доступа к сводке" : watch.snapshot.paused ? "Пауза на обслуживание"
            : watch.stale ? "Последние данные" : !watch.facts.observed ? "Ждём первое измерение"
            : !watch.snapshot.subscribed ? "Ожидаем подписку Dot" : watch.snapshot.remaining === 0 ? "Лимит за сутки исчерпан"
            : watch.snapshot.quiet ? "Автономно · тихие часы" : "Автономно"
        ink: watch.snapshot.subscribed && !watch.stale && !watch.snapshot.paused && watch.snapshot.remaining ? Theme.green : Theme.amber
    }
    Txt {
        Layout.fillWidth: true
        visible: !!watch.facts.observed
        size: 14
        text: visible ? "Marvin Server · " + watch.stamp(watch.facts.observed) +
            (watch.stale ? (watch.edition ? " · устарело к выпуску" : " · данные устарели") : "") : ""
        color: watch.stale ? Theme.amber : Theme.muted
    }
    Txt {
        Layout.fillWidth: true
        text: ["cpu","ram","disk","temperature"].map(k => watch.metric(k)).filter(v => !!v).join("   ·   ")
        visible: !!text
    }
    GridLayout {
        Layout.fillWidth: true
        columns: watch.width > 760 ? 3 : 1
        columnSpacing: 28
        rowSpacing: 7
        Pair {
            Layout.fillWidth: true
            visible: watch.services.length > 0
            label: "Службы"
            value: watch.count(watch.services, "active") + " работают"
            ink: watch.services.some(r => r.state === "failed") ? Theme.danger : Theme.text
        }
        Pair {
            Layout.fillWidth: true
            visible: !!watch.n8n
            label: "n8n"
            value: watch.states[watch.n8n?.state] || ""
            ink: watch.n8n?.state === "ready" ? Theme.text : Theme.amber
        }
        Pair {
            Layout.fillWidth: true
            visible: watch.peers.length > 0
            label: "Устройства"
            value: watch.count(watch.peers, "online") + " в сети"
        }
    }
    Txt {
        Layout.fillWidth: true
        text: watch.services.filter(r => r.state === "failed").map(r => "Сбой · " + watch.target(r.target)).join(", ")
        visible: !!text
        color: Theme.danger
    }
    Pair {
        Layout.fillWidth: true
        visible: !watch.edition && !!watch.snapshot.generation
        label: "За 24 часа"
        value: (8 - (watch.snapshot.remaining || 0)) + " из 8"
    }
    Txt {
        Layout.fillWidth: true
        visible: !!text
        strong: true
        text: watch.latest ? "Отчёт Dot · " + watch.latest : watch.log.length ?
            watch.target(watch.log[0].target) + " · " + watch.phases[watch.log[0].phase] : ""
    }
    Disclosure {
        Layout.fillWidth: true
        visible: !!watch.snapshot.report
        title: "Открыть отчёт"
        Txt { Layout.fillWidth: true; text: watch.snapshot.report ? watch.stamp(watch.snapshot.report.received) : ""; color: Theme.muted }
        RichBody {
            Layout.fillWidth: true
            Layout.preferredHeight: naturalHeight
            rich: watch.snapshot.report?.response || ({})
            allowLinks: false
            interactive: false
            compact: true
        }
    }
    Disclosure {
        Layout.fillWidth: true
        visible: watch.rows.length > 0 || watch.log.length > 0
        title: "Службы и события"
        Repeater {
            model: watch.rows
            delegate: Pair {
                required property var modelData
                Layout.fillWidth: true
                label: watch.target(modelData.target)
                value: watch.states[modelData.state]
            }
        }
        Repeater {
            model: watch.log
            delegate: Txt {
                required property var modelData
                Layout.fillWidth: true
                size: 14
                text: watch.stamp(modelData.observed) + " · " + watch.target(modelData.target) + " · " + watch.phases[modelData.phase]
            }
        }
    }
    Txt {
        Layout.fillWidth: true
        visible: !watch.edition
        size: 14
        text: watch.snapshot.generation ? "Настройки доступны на сервере." :
            "В настройках владельца откройте «Dot на сервере» и разрешите сводку для этого ПК."
        color: Theme.muted
    }
}
