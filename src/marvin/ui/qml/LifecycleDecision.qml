import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: decision
    required property var operation
    readonly property var step: operation.plan?.steps?.[0] || ({})
    readonly property bool review: operation.kind === "plan"
    spacing: 12
    SectionTitle {
        Layout.fillWidth: true; glyph: "shield-check"
        title: ({launch:"Запуск приложения",close:"Штатное закрытие приложения",terminate:"Принудительное завершение",uninstall:"Удаление программы"})[decision.step.method] || ""
    }
    Fact { Layout.fillWidth: true; label: decision.step.source || ""; value: [decision.step.name, decision.step.version].filter(Boolean).join(" · "); glyph: "crosshair" }
    Txt { Layout.fillWidth: true; visible: !!text; text: decision.step.executable || decision.step.publisher || ""; wrapMode: Text.WrapAnywhere }
    Txt { Layout.fillWidth: true; visible: !!decision.step.pid; text: "PID " + (decision.step.pid || "") + " · запуск " + (decision.step.created_ticks ? new Date(Number(decision.step.created_ticks)/10000 - 11644473600000).toLocaleString(Qt.locale("ru_RU"), "dd.MM.yyyy HH:mm:ss") : "") }
    Notice {
        Layout.fillWidth: true
        visible: decision.review
        warning: ["terminate","uninstall"].includes(decision.step.method)
        message: ({launch:"Программа откроется без параметров в текущем сеансе.",
            close:"Windows передаст запрос на закрытие. Приложение может предложить сохранить документ.",
            terminate:"Несохранённые данные будут потеряны. Восстановление памяти процесса недоступно.",
            uninstall:"Windows Installer удалит программу для текущего пользователя. Переустановка потребует отдельного установщика. Автоматический перезапуск отключён."})[decision.step.method] || ""
    }
    Fact { visible: !decision.review; Layout.fillWidth: true; label: "Результат"; value: Theme.status(decision.operation.state); glyph: "list-checks" }
    Txt { visible: !!decision.operation.error; Layout.fillWidth: true; text: Theme.error(decision.operation.error); color: Theme.amber }
    Disclosure {
        Layout.fillWidth: true; title: "Идентичность и подтверждение"
        Pair { Layout.fillWidth: true; label: "Цель"; value: decision.step.identity || "—" }
        Pair { Layout.fillWidth: true; label: "План SHA-256"; value: decision.operation.digest || "—" }
        Pair { Layout.fillWidth: true; label: "Действителен до"; value: Theme.observationTime(new Date((decision.operation.plan?.expires || 0)*1000)) }
    }
}
