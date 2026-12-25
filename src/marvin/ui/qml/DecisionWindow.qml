import QtQuick
import QtQuick.Window
import "X4Reason.js" as X4
import QtQuick.Layouts
import QtQuick.Controls.Basic

Window {
    id: dialog
    objectName: "decisionWindow"
    transientParent: null
    flags: Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint
    property var d: panel.decision
    readonly property string kind: d.kind || ""
    readonly property var plan: d.plan || ({})
    readonly property bool operation: kind === "plan" || kind === "result"
    readonly property var steps: plan.steps || []
    readonly property bool x4: operation && plan.action === "gaming_action" && plan.game === "x4" && !!steps[0]?.caption
    readonly property bool rollback: !!plan.rollback_of
    readonly property string hive: plan.elevation ? "HKLM" : "HKCU"
    readonly property string heading: ({
                                           plan: "Подтверждение операции",
                                           capture: d.engineering ? "Подтвердить изменение инженерного плана?" : d.archive ? "Архивировать запись справочника?" : "Разрешить передачу данных?",
                                           result: ["approved", "running"].includes(d.state) ? "Выполнение операции" :
                                                                                               "Результат операции",
                                           message: "Ответ ChatGPT",
                                           job: "Подробности задачи"
                                       })[kind] || "Marvin"
    title: Theme.profile.toUpperCase() + " · " + heading
    color: Theme.surface
    visible: false
    readonly property int fitWidth: operation && steps.length > 1 ? 724 : kind === "capture" ? 582 : 650
    readonly property int naturalHeight: Math.ceil(contents.implicitHeight + header.implicitHeight +
                                                  actions.implicitHeight + 2 + sheet.spacing * 4 + 44)
    width: 650
    height: 400
    property size lastAuto: Qt.size(0,0)
    property bool fitting: false
    property bool manualHeight: false
    property bool manualWidth: false
    function fitContent() {
        if (!visible || fitting) return;
        fitting = true;
        panel.fitDecision(manualWidth ? width : fitWidth, manualHeight ? height : naturalHeight);
        lastAuto = Qt.size(width,height);
        fitting = false;
    }
    onFitWidthChanged: Qt.callLater(fitContent)
    onNaturalHeightChanged: Qt.callLater(fitContent)
    onWidthChanged: if (visible && !fitting && lastAuto.width && width !== lastAuto.width) manualWidth = true
    onHeightChanged: if (visible && !fitting && lastAuto.height && height !== lastAuto.height) manualHeight = true
    minimumWidth: Math.min(360, Screen.desktopAvailableWidth)
    minimumHeight: 220
    function val(v) {
        return v == null ? "отсутствует" : String(v);
    }
    function path(s) {
        return hive + "\\Software\\MarvinR13Probe" + s.slot;
    }
    readonly property string consentKey: kind === "plan" ? d.digest : kind === "capture" ? d.requestId : ""
    onConsentKeyChanged: {
        if (x4Technical) x4Technical.expanded = false
        scroll.contentY = 0;
        deny.forceActiveFocus();
    }
    function dismiss() {
        if (consentKey || !panel.preferences.animations) { panel.closeDialog(); return; }
        if (!dismissal.running) dismissal.start();
    }
    onDChanged: { dismissal.stop(); sheet.opacity = 1; }
    function animateVisibility() {
        if (visible && panel.preferences.animations) entrance.restart();
        else { entrance.stop(); dismissal.stop(); sheet.opacity=1; }
    }
    NumberAnimation { id: entrance; target: sheet; property: "opacity"; from: 0.86; to: 1; duration: Theme.transition; easing.type: Theme.easing }
    NumberAnimation { id: dismissal; target: sheet; property: "opacity"; to: 0.55; duration: Theme.micro; easing.type: Theme.easing; onFinished: panel.closeDialog() }
    onClosing: function (event) {
        event.accepted = false;
        dismiss();
    }
    Shortcut {
        sequence: "Escape"
        enabled: dialog.visible
        onActivated: dialog.dismiss()
    }
    ColumnLayout {
        id: sheet
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14
        RowLayout {
            id: header
            Layout.fillWidth: true
            Glyph {
                visible: dialog.d.recipient === "codex" || dialog.d.jobKind === "codex" || dialog.d.module === "codex"
                symbol: "codex-branch"; color: Theme.moduleStyle("codex").ink
                Layout.preferredWidth: 32; Layout.preferredHeight: 32
            }
            ColumnLayout {
                Layout.fillWidth: true
                Txt {
                    text: dialog.heading
                    size: 22
                    strong: true
                    Layout.fillWidth: true
                }
                Txt {
                    text: dialog.x4 ? "Gaming · X4: Foundations" : dialog.operation ? "Система · локальное решение" : dialog.kind === "capture"
                                             ? (dialog.d.engineering ? "EDGPT · Инженерия" : dialog.d.archive ? "EDGPT · личный справочник" : dialog.d.file ? "Однократный запрос · System" : "Однократный запрос · Desktop") : "Локальная история"
                    color: Theme.muted
                }
            }
            MarvinButton {
                glyph: "x"
                hint: "Закрыть"
                variant: "ghost"
                onClicked: dialog.dismiss()
            }
        }
        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }
        Flickable {
            id: scroll
            objectName: "decisionScroll"
            clip: true
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: width
            contentHeight: contents.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: MarvinScrollBar {}
            ColumnLayout {
                id: contents
                width: scroll.width - 8
                spacing: 14
                ColumnLayout {
                    visible: !!dialog.d.engineering
                    Layout.fillWidth: true
                    Txt { Layout.fillWidth:true; strong:true; textFormat:Text.PlainText; text:dialog.d.engineering?.title || "" }
                    Txt { Layout.fillWidth:true; textFormat:Text.PlainText; wrapMode:Text.WrapAnywhere; text:dialog.d.engineering?.details || "" }
                }
                Fact {
                    visible: !!dialog.d.archive
                    Layout.fillWidth: true
                    label: "Запись · " + (dialog.d.archive?.entry_id || "") + " · ревизия " + (dialog.d.archive?.revision || "")
                    value: dialog.d.archive?.title || ""
                    glyph: "archive"
                }
                Loader {
                    active: dialog.operation && dialog.plan.action === "application_lifecycle"
                    visible: active
                    Layout.fillWidth: true
                    sourceComponent: LifecycleDecision { operation: dialog.d }
                }
                Loader {
                    active: dialog.operation && dialog.plan.action === "windows_command"
                    visible: active
                    Layout.fillWidth: true
                    sourceComponent: CommandDecision { operation: dialog.d }
                }
                ColumnLayout {
                    visible: dialog.x4
                    Layout.fillWidth: true
                    spacing: 12
                    Txt { Layout.fillWidth:true; size:21; strong:true; text:gameDecision.effect.caption || "" }
                    Card {
                        Layout.fillWidth:true; pad:15; color:Theme.raised
                        Txt { Layout.fillWidth:true; strong:true; text:gameDecision.effect.summary || "" }
                        Txt { Layout.fillWidth:true; color:Theme.muted; size:14; text:X4.consequence(gameDecision.effect) }
                    }
                    Txt { Layout.fillWidth:true; visible:dialog.kind === "plan"; size:14
                        text:"Подтвердите до " + new Date((dialog.plan.expires || 0)*1000).toLocaleTimeString() +
                             ". Перед отправкой сверим условия в игре. Автоматического отката нет." }
                    Txt { Layout.fillWidth:true; visible:dialog.kind === "result"; strong:true
                        color: dialog.d.state === "succeeded" ? Theme.green : Theme.amber
                        text:X4.reason(dialog.d) }
                    Disclosure {
                        id:x4Technical
                        Layout.fillWidth:true
                        Txt { Layout.fillWidth:true; size:13; wrapMode:Text.WrapAnywhere
                            text:[gameDecision.effect.arguments_json, "Ревизия " + dialog.plan.revision,
                                dialog.plan.campaign, dialog.plan.branch, dialog.plan.session, dialog.plan.source_id,
                                dialog.plan.operation_id, dialog.d.digest, dialog.d.error].filter(Boolean).join("\n") }
                    }
                }
                ColumnLayout {
                    visible:dialog.operation && dialog.plan.action === "gaming_action" && !dialog.x4
                    Layout.fillWidth:true
                    property var effect:dialog.steps[0] || ({})
                    id:gameDecision
                    readonly property bool stellar: effect.effect === "stellaris_command"
                    readonly property var params: stellar ? JSON.parse(effect.arguments_json).arguments.params : ({})
                    function render(value) {
                        if (Array.isArray(value)) return value.map(render).join("\n")
                        if (value !== null && typeof value === "object")
                            return Object.keys(value).map(k => k + " = " + render(value[k])).join(" · ")
                        if (typeof value === "boolean") return value ? "Да" : "Нет"
                        return value === null ? "Сброс" : String(value)
                    }
                    Txt { Layout.fillWidth:true; strong:true; text:"Игровое действие · "+(dialog.plan.game || "") }
                    Fact { Layout.fillWidth:true; label:"Изменение"; glyph:"gaming"
                        value:gameDecision.stellar ? gameDecision.effect.caption : gameDecision.effect.description || (gameDecision.effect.effect+" · "+gameDecision.effect.subject+" · "+gameDecision.effect.value) }
                    Fact {
                        objectName: "stellarTarget"
                        visible: gameDecision.stellar && !!gameDecision.effect.summary
                        Layout.fillWidth:true; label:"Цель"; glyph:"gaming"
                        value:gameDecision.effect.summary || ""
                    }
                    Repeater {
                        model: Object.keys(gameDecision.params)
                        Fact {
                            required property string modelData
                            objectName: "stellarArgument-" + modelData
                            Layout.fillWidth:true
                            glyph:"gaming"
                            label:({paused:"Пауза", speed:"Скорость", name:"Название", overwrite:"Заменить сохранение",
                                planet_id:"Планета", fleet_id:"Флот", system_id:"Система", queue:"В очередь",
                                tech_key:"Технология", area:"Область", count:"Количество", design_id:"Проект",
                                action:"Действие", resource:"Ресурс", units:"Объём", file:"Файл",
                                campaign:"Кампания", window_id:"Окно", option_index:"Вариант"})[modelData] || modelData
                            value:gameDecision.render(gameDecision.params[modelData])
                        }
                    }
                    Fact { Layout.fillWidth:true; label:"Устройство · источник · поток"; glyph:"link"
                        value:[dialog.plan.device_id,dialog.plan.producer,dialog.plan.stream].join(" · ") }
                    Fact { Layout.fillWidth:true; label:"Кампания · ветка · сеанс"; glyph:"gaming"
                        value:[dialog.plan.campaign,dialog.plan.branch,dialog.plan.session].join(" · ") }
                    Txt { Layout.fillWidth:true; text:(gameDecision.stellar ? "Отправить приказ в текущем сеансе до " : "Только для ревизии "+dialog.plan.revision+" до ")+
                        new Date((dialog.plan.expires || 0)*1000).toLocaleTimeString()+". Автоматического отката нет." }
                    Txt { Layout.fillWidth:true; visible:dialog.kind === "result"; text:Theme.status(dialog.d.state || "") }
                }
                OperationView {
                    visible: dialog.operation && !["gaming_action", "file_changes", "application_lifecycle", "windows_command"].includes(dialog.plan.action)
                    operation: visible ? dialog.d : ({})
                    Layout.fillWidth: true
                }
                ColumnLayout {
                    visible: dialog.operation && dialog.plan.action === "file_changes"
                    Layout.fillWidth: true
                    Fact { Layout.fillWidth:true; label:"Область файлов"; value:dialog.plan.scope || ""; glyph:"folder"; ink:Theme.blue }
                    Txt { Layout.fillWidth:true; strong:true; text:dialog.plan.risk === "irreversible_files" ? "План включает окончательное удаление" : "Файловая операция" }
                    Repeater {
                        model: dialog.operation && dialog.plan.action === "file_changes" ? dialog.steps : []
                        Card {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            Txt { Layout.fillWidth:true;strong:true;text:({"cleanup_batch":"Окончательная очистка по списку","create_text":"Создать текст","replace_text":"Заменить текст","create_directory":"Создать каталог","remove_empty_directory":"Удалить пустой каталог","copy":"Копировать","move":"Переместить","recycle":"В Корзину","delete":"Удалить окончательно","empty_recycle":"Удалить из Корзины"})[modelData.method] || "" }
                            Txt { Layout.fillWidth:true;text:modelData.path + (modelData.destination ? " → " + modelData.destination : "") }
                            Txt { Layout.fillWidth:true;text:modelData.bytes + " байт" + (modelData.before ? " · исходный размер " + modelData.before.size : "") }
                            Disclosure {
                                Layout.fillWidth:true; visible: dialog.kind === "plan" && !!modelData.content_hash
                                title:"Содержимое после записи"
                                Txt { Layout.fillWidth:true; text:(dialog.d.file_preview || [])[index] || "" }
                            }
                            Txt { Layout.fillWidth:true;visible:!!modelData.content_hash;text:"SHA-256: " + (modelData.content_hash || "") }
                            readonly property var receipt: (dialog.d.file_results || [])[index] || ({})
                            Txt {
                                Layout.fillWidth:true; visible:dialog.kind === "result"
                                text: ({"applied":"Выполнено", "pending":"В ожидании", "intent":"Требуется сверка", "error":"Ошибка", "skipped":"Пропущено"})[receipt.outcome] || receipt.outcome || ""
                            }
                            Txt { Layout.fillWidth:true;visible:!!receipt.reason;text:receipt.reason || "" }
                            Txt {
                                Layout.fillWidth:true;visible:receipt.measured_free_delta != null
                                text:"Оценка удалённых данных: " + receipt.estimated_removed_bytes + " Б · изменение свободного места: " + receipt.measured_free_delta + " Б"
                            }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: !!dialog.d.cleanup_targets
                        readonly property var page: dialog.d.cleanup_targets || ({})
                        Txt { Layout.fillWidth:true; strong:true; text:"Цели очистки: " + (parent.page.total || 0) }
                        Txt { Layout.fillWidth:true; text:"SHA-256: " + (parent.page.manifest_hash || ""); wrapMode: Text.WrapAnywhere }
                        Repeater {
                            model: dialog.d.cleanup_targets?.items || []
                            Txt { required property var modelData; Layout.fillWidth:true
                                text: (modelData.ordinal+1) + ". " + modelData.path + " · " + modelData.bytes + " Б · " + modelData.provider + (modelData.reason ? " · " + modelData.reason : "") }
                        }
                        RowLayout {
                            MarvinButton { text:"Назад"; enabled: (dialog.d.cleanup_offset || 0)>0; onClicked:panel.cleanupPage(Math.max(0,dialog.d.cleanup_offset-20)) }
                            MarvinButton { text:"Далее"; enabled:dialog.d.cleanup_targets?.next_offset != null; onClicked:panel.cleanupPage(dialog.d.cleanup_targets.next_offset) }
                        }
                    }
                    Txt { Layout.fillWidth:true;text:dialog.plan.reversible ? "Восстановление потребует нового решения и проверки файлов." : "Общий откат плана недоступен." }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !!dialog.d.file
                    Layout.fillWidth: true
                    Fact { Layout.fillWidth:true;label:"Передать содержимое файла";value:dialog.d.file || "";glyph:"shield-check";ink:Theme.amber }
                    Txt { Layout.fillWidth:true;text:"Смещение + максимум байтов: " + (dialog.d.byte_range || "") }
                    Txt { Layout.fillWidth:true;text:dialog.d.recipient || "" }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !!dialog.d.target
                    Layout.fillWidth: true
                    spacing: 15
                    RowLayout {
                        Layout.fillWidth:true;spacing:12
                        Tile { glyph:"desktop-focus";ink:Theme.moduleStyle("desktop").ink;implicitWidth:54;implicitHeight:54 }
                        ColumnLayout {
                            Layout.fillWidth:true
                            Txt { text:"Цель захвата";color:Theme.muted;size:13 }
                            Txt { Layout.fillWidth:true;text:dialog.d.target || "";strong:true;size:21 }
                            Txt { Layout.fillWidth:true;text:dialog.d.geometry || "";color:Theme.muted }
                        }
                    }
                    Rectangle { Layout.fillWidth:true;height:1;color:Theme.border }
                    Fact { Layout.fillWidth:true;label:"Получатель одного PNG";value:dialog.d.recipient || "";glyph:"shield-check";ink:Theme.amber }
                    Txt { Layout.fillWidth:true;text:"Снимок включает видимый текст. Для следующей передачи потребуется новое решение.";color:Theme.muted }
                    Disclosure {
                        Layout.fillWidth:true; title:"Идентификатор запроса"
                        Txt { Layout.fillWidth:true;text:dialog.d.requestId || "";size:13;color:Theme.muted }
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "capture" && !dialog.d.target && !dialog.d.file && !dialog.d.engineering && !dialog.d.archive
                    Layout.fillWidth: true
                    spacing: 13
                    Notice {
                        Layout.fillWidth: true
                        message: dialog.d.recipient === "codex" ? "Разрешить захват одного снимка тестового окна и передачу PNG внешней модели OpenAI Codex для чтения кода?" : dialog.d.target ? "Передать один снимок выбранной цели, включая видимый текст?" : "Запрашиваемые данные — один снимок тестового окна Marvin, включая видимый текст."
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: scroll.width < 440 ? 1 : 2
                        uniformCellWidths: true
                        rowSpacing: 10
                        columnSpacing: 10
                        Fact {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            label: "Что передать"
                            value: "Один PNG"
                            glyph: "camera"
                        }
                        Fact {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            label: "Размер"
                            value: dialog.d.geometry || "480 px · до 256 КиБ"
                            glyph: "desktop"
                        }
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: "Цель захвата"
                        value: dialog.d.target || "Marvin R1.1 · Тестовое окно"
                        glyph: "monitor"
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: "Отправитель"
                        value: dialog.d.dot ? "Канал Dot Vision · личность клиента не установлена" : "Неизвестен · через MCP"
                        glyph: "shield-check"
                    }
                    Fact {
                        Layout.fillWidth: true
                        label: "Получатель"
                        value: dialog.d.recipient || "Неизвестный клиент · через MCP"
                        glyph: "shield-check"
                        ink: Theme.amber
                    }
                    Disclosure {
                        Layout.fillWidth: true
                        title: "Идентификатор запроса"
                        Txt {
                            text: dialog.d.requestId || ""
                            Layout.fillWidth: true
                            color: Theme.muted
                        }
                    }
                    Txt {
                        text: "Следующий запрос потребует нового решения."
                        Layout.fillWidth: true
                        color: Theme.muted
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "job"
                    Layout.fillWidth: true
                    spacing: 12
                    SectionTitle {
                        Layout.fillWidth: true
                        title: Theme.job(dialog.d.jobKind || "")
                        glyph: dialog.d.jobKind === "codex" ? "codex-branch" : dialog.d.jobKind === "backup" ? "database" : "hard-drives"
                    }
                    GridLayout {
                        Layout.fillWidth: true
                        columns: 2
                        uniformCellWidths: true
                        Fact {
                            Layout.fillWidth: true
                            label: "Состояние"
                            value: Theme.status(dialog.d.state)
                            glyph: "check-circle"
                            ink: Theme.tone(dialog.d.state)
                        }
                        Fact {
                            Layout.fillWidth: true
                            visible: dialog.d.jobKind !== "codex"
                            label: dialog.d.jobKind === "system_file_analysis" ? "Проверено записей" : dialog.d.jobKind === "edgpt_import" ? "Прочитано файлов" : "Завершено шагов"
                            value: dialog.d.jobKind === "system_file_analysis" ? (dialog.d.scan_progress?.entries?.toLocaleString(Qt.locale("ru_RU")) ?? "Нет данных") : (dialog.d.checkpoint || 0) + " / " + (dialog.d.total || 0)
                            glyph: "list-checks"
                        }
                    }
                    Bar {
                        Layout.fillWidth: true
                        visible: !["codex","system_disk_scan","system_file_analysis"].includes(dialog.d.jobKind)
                        value: 100 * (dialog.d.checkpoint || 0) / Math.max(1, dialog.d.total || 0)
                    }
                    Fact {
                        Layout.fillWidth:true; visible: dialog.d.jobKind === "system_file_analysis" && dialog.d.scan_progress?.rate != null
                        glyph:"pulse"; label:"Скорость на последнем интервале"
                        value:(dialog.d.scan_progress?.rate ?? 0).toLocaleString(Qt.locale("ru_RU"),"f",1)+" записей/с"
                    }
                    Repeater {
                        model: dialog.d.result?.verified || dialog.d.result?.databases || []
                        Fact {
                            required property string modelData
                            Layout.fillWidth: true
                            label: "Хранилище"
                            value: modelData + ".sqlite"
                            glyph: "database"
                            ink: Theme.green
                        }
                    }
                    Notice {
                        Layout.fillWidth: true
                        visible: !!dialog.d.error
                        warning: true
                        message: Theme.error(dialog.d.error)
                    }
                    Disclosure {
                        Layout.fillWidth: true
                        Pair {
                            Layout.fillWidth: true
                            label: "Задача"
                            value: dialog.d.id || ""
                        }
                        Pair {
                            visible: !!dialog.d.result?.backup_id
                            Layout.fillWidth: true
                            label: "Копия"
                            value: dialog.d.result?.backup_id || "—"
                        }
                    }
                }
                ColumnLayout {
                    visible: dialog.kind === "message"
                    Layout.fillWidth: true
                    Txt {
                        text: dialog.d.title || ""
                        strong: true
                        size: 18
                        Layout.fillWidth: true
                    }
                    RichBody {
                        objectName: "historyResponseBody"
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.min(350, Math.max(60, naturalHeight + 6))
                        rich: dialog.d.rich_response || ({})
                        dotRequest: dialog.d.origin === "dot_reply" ? dialog.d.dot_request : null
                        streamDetail: dialog.d.stream?.detail || ""
                        markdown: dialog.d.content_markdown || ""
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: "Доставка"
                        value: Theme.status(dialog.d.delivery)
                    }
                    Pair {
                        Layout.fillWidth: true
                        label: "Источник"
                        value: dialog.d.source || "—"
                    }
                }
            }
        }
        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: Theme.border
        }
        RowLayout {
            id: actions
            Layout.fillWidth: true
            Item {
                Layout.fillWidth: true
            }
            MarvinButton {
                text: "Скопировать"
                visible: dialog.kind === "message"
                glyph: "copy"
                onClicked: panel.copyResponse(dialog.d)
            }
            MarvinButton {
                visible: dialog.kind === "result" && (dialog.d.steps || []).includes("applied") && !dialog.rollback && !!dialog.plan.reversible
                text: "Подготовить откат"
                enabled: !panel.action
                onClicked: panel.rollback(dialog.plan.operation_id)
            }
            MarvinButton {
                visible: dialog.kind === "result" && dialog.plan.action === "windows_command"
                         && ["approved", "running"].includes(dialog.d.state)
                text: "Остановить команду"
                variant: "danger"
                onClicked: panel.cancelJob(dialog.d.task_id)
            }
            MarvinButton {
                visible: dialog.kind === "job" && dialog.d.jobKind !== "edgpt_import" && ["running", "queued"].includes(dialog.d.state)
                text: "Отменить задачу"
                onClicked: {
                    panel.cancelJob(dialog.d.id);
                    panel.closeDialog();
                }
            }
            MarvinButton {
                id: deny
                objectName: "declineDecision"
                text: ["plan", "capture"].includes(dialog.kind) ? "Отклонить" : "Закрыть"
                onClicked: dialog.dismiss()
            }
            MarvinButton {
                objectName: "approveDecision"
                visible: dialog.kind === "plan" || dialog.kind === "capture"
                enabled: !!dialog.consentKey && panel.presentedDecision === dialog.consentKey
                variant: "primary"
                text: dialog.kind === "capture" ? "Разрешить один раз"
                      : dialog.plan.action === "windows_command" && dialog.plan.elevation
                        ? "Запросить UAC" : dialog.plan.verification_code ? "Только эту команду" : "Подтвердить этот план"
                property string pressedId: ""
                property string pressedDigest: ""
                onPressed: {
                    pressedId = dialog.plan.operation_id || dialog.d.requestId || "";
                    pressedDigest = dialog.d.digest || "";
                }
                onClicked: {
                    if (dialog.kind === "plan")
                        panel.decide(pressedId, pressedDigest, true);
                    else if (dialog.kind === "capture" && pressedId === dialog.d.requestId)
                        panel.resolveCapture(true);
                }
            }
        }
    }
    onVisibleChanged: {
        animateVisibility();
        if (visible) {
            manualHeight = false;
            manualWidth = false;
            lastAuto = Qt.size(0,0);
            Qt.callLater(fitContent);
            if (x4Technical) x4Technical.expanded = false
        scroll.contentY = 0;
            deny.forceActiveFocus();
        }
    }
}
