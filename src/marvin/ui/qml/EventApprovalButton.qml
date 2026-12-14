import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: choice
    required property var lease
    required property string approvalAction
    required property string text
    property alias glyph: confirm.glyph
    property alias variant: confirm.variant
    property alias buttonName: confirm.objectName
    readonly property string offer: lease?.indefinite_token || ""
    onOfferChanged: lifetime.checked = false
    spacing: 4

    RowLayout {
        visible: !!choice.offer
        Switcher {
            id: lifetime
            objectName: choice.buttonName + "Indefinite"
            label: qsTranslate("EventApprovalButton", "Allow subscription until revoked")
        }
        Txt { text: qsTranslate("EventApprovalButton", "Indefinite, until revoked"); size: 14 }
    }
    MarvinButton {
        id: confirm
        property var pressedProposal: null
        enabled: !!choice.lease?.proposal_token
        text: !choice.offer ? choice.text : lifetime.checked ? qsTranslate("EventApprovalButton", "Confirm until revoked") : qsTranslate("EventApprovalButton", "Allow for 30 days")
        function presentedProposal() {
            return { action: choice.approvalAction, url: choice.lease?.pending_url,
                     token: lifetime.checked && choice.offer ? choice.offer : choice.lease?.proposal_token };
        }
        onPressed: pressedProposal = presentedProposal()
        onCanceled: pressedProposal = null
        onClicked: {
            // Refreshing either the address or term cannot change a decision in flight.
            const decision = pressedProposal || presentedProposal();
            pressedProposal = null;
            if (decision.url && decision.token)
                panel.dotAction(decision.action, decision.url, { proposal_token: decision.token });
        }
    }
}
