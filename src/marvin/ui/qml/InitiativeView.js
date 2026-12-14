.pragma library

function modes() { return [
    ["off", qsTranslate("InitiativeView", "Replies only"), qsTranslate("InitiativeView", "Replies when you contact Dot.")],
    ["important", qsTranslate("InitiativeView", "Important notifications"), qsTranslate("InitiativeView", "Reports important events in selected categories.")],
    ["active", qsTranslate("InitiativeView", "Active assistant"), qsTranslate("InitiativeView", "Detects events and researches allowed projects.")],
    ["companion", qsTranslate("InitiativeView", "Proactive companion"), qsTranslate("InitiativeView", "Also tracks developments and suggests follow-up discussions.")]
] }
function labels() { return {development:qsTranslate("InitiativeView", "Development"), games:qsTranslate("InitiativeView", "Games"), system:qsTranslate("InitiativeView", "System"), news:qsTranslate("InitiativeView", "News"), everyday:qsTranslate("InitiativeView", "Conversation"), calendar:qsTranslate("InitiativeView", "Calendar"), tasks:qsTranslate("InitiativeView", "Tasks")} }
function findingStates() { return {new:qsTranslate("InitiativeView", "New finding"), deferred:qsTranslate("InitiativeView", "Deferred"), awaiting_consent:qsTranslate("InitiativeView", "Manual start"), analyzing:qsTranslate("InitiativeView", "Research in progress"), fixing:qsTranslate("InitiativeView", "Preparing fix"), pr_created:qsTranslate("InitiativeView", "PR created"), not_confirmed:qsTranslate("InitiativeView", "Unconfirmed"), failed:qsTranslate("InitiativeView", "Error")} }
var icons = {message:"chat-text", research:"magnifying-glass", finding:"magnifying-glass", codex:"codex-branch", event:"pulse", operation:"shield-check"}
function titles() { return {message:qsTranslate("InitiativeView", "Dot message"), research:qsTranslate("InitiativeView", "Research"), finding:qsTranslate("InitiativeView", "Finding"), codex:qsTranslate("InitiativeView", "Codex task"), event:qsTranslate("InitiativeView", "Event"), operation:qsTranslate("InitiativeView", "Operation")} }

function operationTitle(op) {
    if (op.plan.action === "windows_command")
        return (op.plan.elevation ? qsTranslate("InitiativeView", "Administrator · ") : qsTranslate("InitiativeView", "Command · ")) + op.plan.steps[0].shell
    if (op.plan.action === "application_lifecycle")
        return ({launch:qsTranslate("InitiativeView", "Start"), close:qsTranslate("InitiativeView", "Close"), terminate:qsTranslate("InitiativeView", "End"), uninstall:qsTranslate("InitiativeView", "Removal")})[op.plan.steps[0].method] + " · " + op.plan.steps[0].name
    if (op.plan.action === "file_changes")
        return op.plan.rollback_of ? qsTranslate("InitiativeView", "Restore files") : qsTranslate("InitiativeView", "File operation")
    return (op.plan.rollback_of ? qsTranslate("InitiativeView", "Restore value") : qsTranslate("InitiativeView", "Change value")) +
           (op.plan.scope === "user" ? qsTranslate("InitiativeView", " in user registry") : qsTranslate("InitiativeView", " in system registry"))
}
function eventTitles() { return {
    "system.resource_alert":qsTranslate("InitiativeView", "System load"), "system.process_growth":qsTranslate("InitiativeView", "Process memory growth"),
    "system.log_error_cluster":qsTranslate("InitiativeView", "Recurring Windows errors"), "system.network_degraded":qsTranslate("InitiativeView", "Local network issue"),
    "system.volume_space":qsTranslate("InitiativeView", "Free disk space"), "system.free_space_drop":qsTranslate("InitiativeView", "Rapid drop in free space"),
    "system.folder_growth":qsTranslate("InitiativeView", "Folder growth"), "system.disk_health_degraded":qsTranslate("InitiativeView", "Disk health declined"),
    "system.file_analysis_completed":qsTranslate("InitiativeView", "File analysis result"), "edgpt.session":qsTranslate("InitiativeView", "Game session started"),
    "edgpt.navigation_risk":qsTranslate("InitiativeView", "Ship fuel or hull"), "edgpt.mission_attention":qsTranslate("InitiativeView", "Mission needs attention"),
    "edgpt.source_degraded":qsTranslate("InitiativeView", "Stale game data"), "core.component_failed":qsTranslate("InitiativeView", "Component failure"),
    "core.operation_needs_review":qsTranslate("InitiativeView", "Operation needs review"), "core.update_available":qsTranslate("InitiativeView", "Update available"),
    "core.update_check_failed":qsTranslate("InitiativeView", "Failed to check GitHub releases"),
    "core.update_rollback":qsTranslate("InitiativeView", "Previous version restored"), "core.readiness_degraded":qsTranslate("InitiativeView", "Marvin partially ready"),
    "codex.task_completed":qsTranslate("InitiativeView", "Codex result")
} }
function skipped() { return {category:qsTranslate("InitiativeView", "Mode or topic off"), source:qsTranslate("InitiativeView", "Source off"), paused:qsTranslate("InitiativeView", "Initiative paused"),
    priority:qsTranslate("InitiativeView", "Important events only"), quiet:qsTranslate("InitiativeView", "Quiet hours"), permission:qsTranslate("InitiativeView", "No access"), receiver:qsTranslate("InitiativeView", "No recipient"),
    cooldown:qsTranslate("InitiativeView", "Repeat interval"), expired:qsTranslate("InitiativeView", "Data out of date"), budget:qsTranslate("InitiativeView", "Budget exhausted"), interval:qsTranslate("InitiativeView", "Event interval")} }
function rows(s, theme) {
    let out = []
    for (const m of s.messages || []) {
        const event = m.category.startsWith("initiative.") ? m.category.slice(11) : ""
        out.push({key:m.id, kind:"message", state:m.delivery, at:Date.parse(m.at)/1000, title:m.title,
                  status:theme.status(m.delivery), message:m.id, event:event})
    }
    const researchStates = {open:qsTranslate("InitiativeView", "In progress"), no_finding:qsTranslate("InitiativeView", "Completed without findings"), saved:qsTranslate("InitiativeView", "Finding saved"), duplicate:qsTranslate("InitiativeView", "Already queued"), known:qsTranslate("InitiativeView", "Match found")}
    for (const r of s.research || [])
        out.push({key:r.id, kind:"research", state:r.state, at:r.created, title:r.repo, detail:labels()[r.category],
                  status:r.state === "open" && r.expires <= Date.now()/1000 ? qsTranslate("InitiativeView", "Expired") : researchStates[r.state], discovery:r.discovery_id})
    for (const f of s.discoveries?.items || [])
        out.push({key:f.id, kind:"finding", state:f.state, at:f.updated || f.created, title:f.hypothesis, detail:f.repo,
                  status:findingStates()[f.state], discovery:f.id})
    for (const d of s.delegations || [])
        out.push({key:d.id, kind:"codex", state:d.state, at:d.finished || d.created, title:({explain_measurements:qsTranslate("InitiativeView", "Explain metrics"), analyze_technical_event:qsTranslate("InitiativeView", "Event analysis"), compare_observations:qsTranslate("InitiativeView", "Compare observations")})[d.reason] || titles.codex,
                  status:theme.status(d.state), detail:[d.model, d.result, d.error && theme.error(d.error)].filter(Boolean).join("\n"), task:d.finished ? "" : d.id})
    for (const e of s.history || []) {
        if (e.message_id && out.some(r => r.message === e.message_id)) continue
        out.push({key:e.id, kind:"event", state:e.state, at:e.observed, title:eventTitles()[e.kind] || labels()[e.category] || titles.event,
                  detail:skipped()[e.skip] || ({api_quota:qsTranslate("InitiativeView", "GitHub API quota exhausted"), forbidden:qsTranslate("InitiativeView", "GitHub denied access (HTTP 403)"),
                      rate_limited:qsTranslate("InitiativeView", "GitHub rate limit reached"), http:qsTranslate("InitiativeView", "HTTP error during check"),
                      connection:qsTranslate("InitiativeView", "Cannot connect to GitHub"), metadata:qsTranslate("InitiativeView", "Could not check release metadata")})[e.check_reason] || "",
                  status:({source_expired_during_dwell:qsTranslate("InitiativeView", "Data expired while waiting"),
                           source_expired_before_delivery:qsTranslate("InitiativeView", "Data expired before sending"),
                           delivery_window_closed:qsTranslate("InitiativeView", "Send deadline passed")})[e.expiry_reason] ||
                         ({waiting:qsTranslate("InitiativeView", "Pending"),sending:qsTranslate("InitiativeView", "Sending"),delivered:e.investigated_at ? qsTranslate("InitiativeView", "Research in progress") : qsTranslate("InitiativeView", "Delivered"), suppressed:qsTranslate("InitiativeView", "Skipped"),rate_limited:qsTranslate("InitiativeView", "Rate limit"),answered:qsTranslate("InitiativeView", "Report received"),superseded:qsTranslate("InitiativeView", "Status returned to normal"),revoked:qsTranslate("InitiativeView", "Access revoked")})[e.state] || theme.status(e.state),
                  message:e.message_id, event:e.message_id ? e.id : ""})
    }
    return out.sort((a,b) => b.at-a.at || a.key.localeCompare(b.key))
}

function latestReports(s, requests, theme) {
    const reports = []
    const linked = new Set()
    const findings = s.discoveries?.items || []
    for (const m of s.reports || []) {
        const event = (s.history || []).find(e => e.id === m.event_id || e.message_id === m.id)
        const finding = findings.find(f => f.id === m.discovery_id)
        if (finding) linked.add(finding.id)
        const request = (requests || []).find(r => "dot:"+r.id === m.id)
        reports.push({key:m.id, message:m.id, category:event?.category || finding?.category, at:Date.parse(m.at)/1000, title:m.title,
            detail:m.detail || request?.question || finding?.hypothesis || "",
            source:[event?.provider || finding?.repo || (request ? qsTranslate("InitiativeView", "Dot request") : "Dot"),
                    (event?.executor_source || m.executor_source || "Dot") !== "Dot" ? (event?.executor_source || m.executor_source) : ""].filter(Boolean).join(" · "),
            status:theme.status(m.delivery), state:m.delivery})
    }
    for (const event of s.history || []) {
        if (event.briefing_id && !reports.some(r => r.message && r.message === event.message_id)) {
            reports.push({key:event.id, briefing:event.briefing_id, category:event.category, title:qsTranslate("InitiativeView", "Briefing addendum"),
                detail:labels()[event.category] || event.kind, source:event.provider || "Dot",
                at:Date.parse(event.briefing_received)/1000 || event.observed, status:qsTranslate("InitiativeView", "Saved in briefing"),state:"stored"})
        }
    }
    for (const f of findings) {
        if (!linked.has(f.id))
            reports.push({key:f.id, discovery:f.id, category:f.category, title:f.hypothesis, detail:f.repo,
                source:labels()[f.category] || f.category, status:findingStates()[f.state], state:f.state, at:f.updated || f.created})
    }
    return reports.sort((a,b) => b.at-a.at || a.key.localeCompare(b.key)).slice(0,3)
}
function elapsed(seconds) {
    const total = Math.max(0, Math.floor(seconds))
    return total < 60 ? total + qsTranslate("InitiativeView", " s") : Math.floor(total/60) + qsTranslate("InitiativeView", " min ") + total%60 + qsTranslate("InitiativeView", " s")
}
function runningResearch(s,requests,now) {
    let running = []
    for (const r of s.research || [])
        if (r.state === "open" && r.expires > now) running.push({title:r.repo, since:r.created})
    for (const e of s.history || [])
        if (e.investigated_at && !e.message_id && ["sending","delivered"].includes(e.state) && e.reply_by > now)
            running.push({title:qsTranslate("InitiativeView", "Investigating event · ") + (labels()[e.category] || e.provider), since:e.investigated_at})
    for (const r of requests || [])
        if (r.state === "running" && r.started_at && r.expires > now) running.push({title:r.question,since:r.started_at})
    return running.sort((a,b)=>b.since-a.since)[0] || null
}
