import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "DotCategories.js" as Categories

Popup {
    id: prompt
    required property var window
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(510, window.width - 28)
    padding: 20
    modal: true
    focus: true
    closePolicy: Popup.NoAutoClose

    // Keep the displayed proposal first even when another channel arrives.
    property string selected: ""
    readonly property var offers: [
        { lease: panel.dot, action: "approve_callback", title: "Ручные запросы",
          purpose: "Получатель будет получать ваши вопросы и сможет отправлять ответы в Marvin." },
        { lease: panel.dot.briefing_subscription, action: "approve_briefing", title: "Брифинг",
          purpose: "Получатель будет получать запросы на подготовку брифинга." },
        { lease: panel.dot.initiative?.subscription, action: "approve_initiative", title: "Инициативность",
          purpose: "Получатель будет получать выбранные значимые события и сможет предлагать действия." }
    ].filter(item => item.lease?.pending_url && item.lease?.proposal_token && item.lease?.event_name)
    onOffersChanged: {
        if (!offers.some(item => item.lease.proposal_token === selected))
            selected = offers[0]?.lease.proposal_token || "";
    }
    readonly property var current: offers.find(item => item.lease.proposal_token === selected) || offers[0]
    readonly property var lease: current?.lease
    visible: !!lease && window.visible && !window.booting && !panel.decision.kind
    background: Rectangle { radius: 14; color: Theme.surface; border.color: Theme.highlight }
    contentItem: ColumnLayout {
        spacing: 12
        RowLayout {
            Layout.fillWidth: true
            Tile { glyph: "shield-check"; ink: Theme.blue }
            SectionTitle {
                Layout.fillWidth: true
                title: prompt.current?.title || ""
                subtitle: "Подключение Dot" + (prompt.offers.length > 1 ? " · Осталось " + prompt.offers.length : "")
            }
        }
        Txt { Layout.fillWidth: true; text: prompt.current?.purpose || "" }
        Txt { Layout.fillWidth: true; color: Theme.amber; text: Categories.approvalText(prompt.lease); size: 14 }
        Txt { text: "Проверьте адрес получателя"; strong: true }
        Flickable {
            id: receiver
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(76, address.implicitHeight)
            contentHeight: address.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: MarvinScrollBar {}
            Txt {
                id: address
                objectName: "dotConsentAddress"
                width: receiver.width - 12
                text: prompt.lease?.pending_url || ""
                onTextChanged: receiver.contentY = 0
                wrapMode: Text.WrapAnywhere
                size: 14
            }
        }
        Txt {
            Layout.fillWidth: true
            color: Theme.muted
            size: 14
            text: prompt.lease?.permanent_grant
                ? "Локальное согласие действует до отзыва при тех же правах. После истечения аренды или смены ключа потребуется новое подтверждение."
                : "Разрешение действует только в текущем сеансе. После проверки адреса начнётся доставка."
        }
        RowLayout {
            Layout.fillWidth: true
            MarvinButton {
                objectName: "rejectDotReceiver"
                text: "Отклонить"
                Layout.alignment: Qt.AlignBottom
                property var decision: null
                onPressed: decision = prompt.lease
                onCanceled: decision = null
                onClicked: {
                    const target = decision || prompt.lease;
                    decision = null;
                    if (target)
                        panel.dotAction("reject_receiver", target.pending_url,
                                        { event_name: target.event_name, proposal_token: target.proposal_token });
                }
            }
            Item { Layout.fillWidth: true }
            EventApprovalButton {
                buttonName: "allowDotReceiver"
                lease: prompt.lease
                approvalAction: prompt.current?.action || ""
                text: "Разрешить"
                variant: "primary"
            }
        }
    }
}
