.pragma library
function labels() { return {
    calendar: qsTranslate("DotCategories", "Calendar"), system: qsTranslate("DotCategories", "System"), projects: qsTranslate("DotCategories", "Projects"),
    edgpt: "Elite Dangerous", news: qsTranslate("DotCategories", "News and interests"), tasks: qsTranslate("DotCategories", "Tasks"), recommendations: qsTranslate("DotCategories", "Recommendations")
} }
var icons = {calendar:"dot-calendar",system:"cpu",projects:"folder",edgpt:"planet",news:"book-open",tasks:"list-checks",recommendations:"lightning"}
function levels() { return {info:qsTranslate("DotCategories", "Information"),warning:qsTranslate("DotCategories", "Important"),critical:qsTranslate("DotCategories", "Critical")} }
function stamp(value) {
    return value ? new Date(value).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "dd MMM yyyy, HH:mm:ss") : qsTranslate("DotCategories", "Time unknown")
}
function freshness() { return {fresh:qsTranslate("DotCategories", "Fresh data"), stale:qsTranslate("DotCategories", "Out of date"), unknown:qsTranslate("DotCategories", "Time unknown")} }
var colors = {calendar:"#ddb6e7",system:"#9ed2fc",projects:"#b5c5fc",edgpt:"#f5bd80",news:"#88d5cf",tasks:"#acd39b",recommendations:"#ecd196"}

function deadline(card) {
    if (!card || !card.observed_at || card.source_deadline === null) return NaN
    const stated = Date.parse(card.observed_at) + (card.fresh_for_seconds ?? 3600) * 1000
    return card.source_deadline === undefined ? stated : Math.min(stated, card.source_deadline * 1000)
}
function observation(card, now) {
    if (!card) return "absent"
    if (card.availability === "unavailable") return "unavailable"
    if (card.availability === "last_known") return "stale"
    const until = deadline(card)
    return !Number.isFinite(until) ? "unknown" : now >= until ? "stale" : "fresh"
}
function observations() { return {absent:qsTranslate("DotCategories", "No information"), unavailable:qsTranslate("DotCategories", "Source unavailable"), unknown:qsTranslate("DotCategories", "Freshness unknown"),
                    stale:qsTranslate("DotCategories", "Observation out of date"), fresh:qsTranslate("DotCategories", "Observation current")} }

function approvalText(lease) {
    const reasons = {key_changed: qsTranslate("DotCategories", "Recipient key changed"), lifetime: qsTranslate("DotCategories", "Recipient requests a subscription without expiry"), new_receiver: qsTranslate("DotCategories", "New recipient"), receiver_changed: qsTranslate("DotCategories", "Recipient address changed"),
        identity_changed: qsTranslate("DotCategories", "Saved subscription belongs to a different device or channel identity"),
        grant_changed: qsTranslate("DotCategories", "Permissions changed or saved consent needs renewal"), expired: qsTranslate("DotCategories", "Subscription expired")}
    return (reasons[lease?.approval_reason] || qsTranslate("DotCategories", "Confirm address")) +
        (lease?.proposal_expires_at ? qsTranslate("DotCategories", " · Confirm by ") + new Date(lease.proposal_expires_at * 1000).toLocaleTimeString(Qt.locale(Qt.uiLanguage || "ru_RU"), "HH:mm:ss") : "")
}
function isolated() { return qsTranslate("DotCategories", "Dot Events unavailable in PR Testing") }
function expired() { return qsTranslate("DotCategories", "Subscription expired without renewal. In the existing Dot task chat, ask to register this event again (events/subscribe). Confirm the address in Marvin. Do not create another task.") }
function verification(lease) {
    return qsTranslate("DotCategories", "Recipient verification failed. ") + (lease?.subscribed ? qsTranslate("DotCategories", "Previous subscription still active. ") : "") +
        qsTranslate("DotCategories", "Check the channel log and ask Dot to register again in the existing task.")
}
function subscriptionStates() { return {
    pr_testing: isolated(), challenge_failed: qsTranslate("DotCategories", "Recipient verification error"),
    unsubscribed: qsTranslate("DotCategories", "Recipient unsubscribed"), idle: qsTranslate("DotCategories", "Waiting for registration request"), revoked: qsTranslate("DotCategories", "Consent revoked"), waiting_approval: qsTranslate("DotCategories", "Waiting for local approval"),
    approved: qsTranslate("DotCategories", "Recipient verified · awaiting registration"), verifying: qsTranslate("DotCategories", "Checking callback connection"),
    registered: qsTranslate("DotCategories", "Subscription registered"), expired: qsTranslate("DotCategories", "Subscription expired"), restore_required: qsTranslate("DotCategories", "Subscription recovery required"),
    permission_error: qsTranslate("DotCategories", "No event access"), delivery_error: qsTranslate("DotCategories", "Delivery failed"),
    external_error: qsTranslate("DotCategories", "Recipient returned an error")
} }
function registration() { return {
    "delivery.http_status":qsTranslate("DotCategories", "Delivery · recipient HTTP response"), "delivery.connection_error":qsTranslate("DotCategories", "Connection error during delivery"),
    "capability.advertised":qsTranslate("DotCategories", "Marvin advertised event support"),
    "events/list":qsTranslate("DotCategories", "Received events/list"), "catalog.returned":qsTranslate("DotCategories", "Event catalogue sent"),
    "events/subscribe":qsTranslate("DotCategories", "Received events/subscribe"), "events/unsubscribe":qsTranslate("DotCategories", "Received events/unsubscribe"),
    "invalid.event_or_arguments":qsTranslate("DotCategories", "Unknown event or filters"), "invalid.delivery":qsTranslate("DotCategories", "Unknown delivery method"),
    "invalid.callback_url":qsTranslate("DotCategories", "Invalid HTTPS address"), "invalid.signing_key":qsTranslate("DotCategories", "Invalid key format"),
    "invalid.lifetime":qsTranslate("DotCategories", "Invalid subscription duration"), "approval.requested":qsTranslate("DotCategories", "Waiting for device approval"),
    "approval.granted":qsTranslate("DotCategories", "Address confirmed on device"), "challenge.started":qsTranslate("DotCategories", "Sending verification request"),
    "challenge.http_status":qsTranslate("DotCategories", "Recipient HTTP response"), "challenge.rejected":qsTranslate("DotCategories", "Recipient did not confirm verification"),
    "challenge.timeout":qsTranslate("DotCategories", "Verification timed out"), "challenge.dns_error":qsTranslate("DotCategories", "Address resolution error"),
    "challenge.tls_error":qsTranslate("DotCategories", "Secure connection failed"), "challenge.connection_error":qsTranslate("DotCategories", "Connection failed"),
    "challenge.verified":qsTranslate("DotCategories", "Recipient confirmed verification"), "subscription.saved":qsTranslate("DotCategories", "Subscription saved"),
    "consent.saved":qsTranslate("DotCategories", "Consent saved until revoked"), "consent.unreadable":qsTranslate("DotCategories", "Could not read consent"),
    "approval.expired":qsTranslate("DotCategories", "Offer expired"), "approval.rejected":qsTranslate("DotCategories", "Recipient rejected"),
    "subscription.resumed":qsTranslate("DotCategories", "Saved subscription restored"),
    "subscription.lifetime":qsTranslate("DotCategories", "Requested duration"), "subscription.disconnected":qsTranslate("DotCategories", "Reason subscription ended"),
    "subscription.expired":qsTranslate("DotCategories", "Lease expired"),
    "subscription.refreshed":qsTranslate("DotCategories", "Subscription renewed"), "unsubscribe.complete":qsTranslate("DotCategories", "Unsubscription processed"),
    "subscription.storage_error":qsTranslate("DotCategories", "Could not save subscription on device"),
    "rpc.error":qsTranslate("DotCategories", "Registration failed")
} }
