import QtQuick

MarvinButton {
    required property var lease
    required property string approvalAction
    property var pressedProposal: null
    enabled: !!lease?.proposal_token
    function presentedProposal() {
        return { url: lease?.pending_url, token: lease?.proposal_token };
    }
    onPressed: pressedProposal = presentedProposal()
    onCanceled: pressedProposal = null
    onClicked: {
        // The panel may refresh between press and release, including for the same URL.
        const decision = pressedProposal || presentedProposal();
        pressedProposal = null;
        if (decision.url && decision.token)
            panel.dotAction(approvalAction, decision.url, { proposal_token: decision.token });
    }
}
