package dev.marvin.app

import android.app.Activity
import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject

internal const val OPEN_AGENT = "dev.marvin.app.AGENT."
private val uuid = Regex("[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")

internal data class AgentState(
    val available: Boolean = false, val online: Boolean = false, val owner: Boolean = false,
    val threads: List<JSONObject> = emptyList(), val models: List<JSONObject> = emptyList(),
    val jobs: List<JSONObject> = emptyList(), val thread: String = "",
    val busy: Boolean = false, val error: String = "", val unread: Set<String> = emptySet(),
    val truncated: Boolean = false, val scope: String = "", val loading: Boolean = false,
    val decisions: Set<String> = emptySet()
)

private fun JSONObject.rows(key: String) = optJSONArray(key)?.let { a ->
    List(a.length()) { a.getJSONObject(it) }
}.orEmpty()

// Only the connection poll consumes actions. Network retries must never replay them.
internal object AgentChat {
    val state = MutableStateFlow(AgentState())
    private var opened = false
    private var draft = ""
    private var pending: JSONObject? = null
    private var sent: JSONObject? = null
    private var known = ""
    private var currentScope = ""
    private var resumeThread = ""
    private var lastRole: Boolean? = null
    private var unreadBeforeDisconnect = emptySet<String>()
    private var interruption = ""
    private val notices = AgentNotices()

    @Synchronized fun open(thread: String = "") {
        if (thread.isNotEmpty() && !uuid.matches(thread)) return
        opened = true
        draft = ""
        known = ""
        resumeThread = thread
        state.value = state.value.copy(thread = thread, jobs = emptyList(), error = "", truncated = false, loading = true)
    }

    @Synchronized fun close() {
        opened = false
        draft = ""
        resumeThread = ""
        known = ""
        state.value = state.value.copy(thread = "", threads = emptyList(), jobs = emptyList(),
            models = emptyList(), error = "", truncated = false, loading = false)
    }

    @Synchronized fun newThread() {
        if (state.value.busy) return
        val thread = id()
        val models = state.value.models
        open(thread)
        draft = thread
        state.value = state.value.copy(models = models, loading = false)
    }

    @Synchronized fun refresh() {
        known = ""
        state.value = state.value.copy(error = "")
    }

    private fun enqueue(s: AgentState, action: JSONObject) {
        if (!opened || !s.online || s.busy || s.loading || s.thread.isEmpty() || s.scope.isEmpty()) return
        pending = action.put("thread", s.thread).put("request", id()).put("scope", s.scope)
        state.value = s.copy(busy = true, error = "")
    }

    @Synchronized fun send(text: String, model: String) {
        val s = state.value
        val input = text.trim()
        if (input.length !in 1..6000 || model != "auto" &&
            s.models.none { it.optString("id") == model && !it.optBoolean("blocked") }) return
        enqueue(s, obj("action" to "send", "text" to input, "model" to model))
    }

    @Synchronized fun cancel(id: String) {
        val s = state.value
        if (s.jobs.any { it.optString("id") == id && it.optBoolean("can_cancel") })
            enqueue(s, obj("action" to "cancel", "id" to id))
    }

    @Synchronized fun decide(activity: Activity, job: JSONObject, approve: Boolean) {
        val s = state.value
        val jobId = job.optString("id")
        val ticket = job.optJSONObject("approval")?.optString("ticket") ?: return
        if (!s.owner || !s.online || s.busy || !opened || !Controls.visible || job !in s.jobs) return
        fun submit() = synchronized(this) {
            val now = state.value
            val action = now.jobs.firstOrNull { it.optString("id") == jobId }?.optJSONObject("approval")
            if (activity.isFinishing || activity.isDestroyed || !opened || now.thread != s.thread ||
                now.scope != s.scope || !now.owner || now.busy || !now.online) return@synchronized
            if (action == null || action.optString("ticket") != ticket ||
                action.optLong("expires") <= System.currentTimeMillis()) {
                state.value = now.copy(error = "Запрос изменился или истёк. Обновите чат.")
            } else {
                enqueue(now, obj("action" to if (approve) "approve" else "deny",
                    "id" to jobId, "ticket" to ticket))
            }
        }
        if (!approve) return submit()
        confirmAgentAction(activity, ::submit) { message ->
            synchronized(this) {
                if (state.value.scope == s.scope && state.value.thread == s.thread)
                    state.value = state.value.copy(error = message)
            }
        }
    }

    @Synchronized fun attach(frame: JSONObject) {
        val s = state.value
        val next = pending ?: when {
            !opened || s.scope.isEmpty() -> obj("action" to "sync")
            s.thread.isEmpty() || s.thread == draft -> obj("action" to "list")
            else -> obj("action" to "read", "thread" to s.thread)
        }.apply {
            if (s.scope.isNotEmpty()) put("scope", s.scope)
            if (known.isNotEmpty()) put("known", known)
        }
        sent = next
        pending = null
        frame.put("agent", next)
    }

    @Synchronized fun clear(context: Context, detached: Boolean = false) {
        if (sent?.optString("action") == "send" && sent?.optString("thread") == draft) draft = ""
        if (state.value.scope == currentScope) unreadBeforeDisconnect = state.value.unread
        if (sent?.has("request") == true) interruption = "Связь прервалась. Проверьте историю перед повтором."
        if (pending != null) interruption = "Связь прервалась. Запрос не отправлен."
        pending = null
        sent = null
        known = ""
        if (detached) {
            interruption = ""
            lastRole = null
            unreadBeforeDisconnect = emptySet()
            currentScope = ""
            resumeThread = ""
            draft = ""
            notices.reset(context)
        }
        state.value = AgentState()
    }

    @Synchronized fun receive(context: Context, data: JSONObject?) {
        val query = sent ?: return
        sent = null
        val scope = data?.optString("scope").orEmpty()
        if (data == null || data.optInt("version") != 1 || scope.isEmpty())
            return clear(context, detached = true)
        if (currentScope.isNotEmpty() && currentScope != scope) clear(context, detached = true)
        currentScope = scope
        val s = state.value.let {
            if (it.scope.isEmpty()) it.copy(available = true, scope = scope, thread = resumeThread,
                unread = unreadBeforeDisconnect,
                loading = opened && (resumeThread.isEmpty() || resumeThread != draft)) else it
        }
        val mutation = query.has("request")
        if (data.has("error")) {
            known = ""
            val beforeSend = pending != null
            if (beforeSend) interruption = "Запрос не отправлен. Проверьте соединение."
            val reason = if (beforeSend) interruption else when (data.optString("error")) {
                "forbidden" -> "Нет доступа к этому чату."
                "stale" -> "Запрос изменился или истёк. Обновите чат."
                "busy" -> "Марвин занят. Попробуйте ещё раз."
                "invalid" -> "Проверьте сообщение и выбранную модель."
                "unknown" -> "Подтверждения нет. Проверьте историю перед повтором."
                else -> "Агент пока недоступен. Повторяем подключение."
            }
            val offline = data.optString("error") == "unavailable"
            val retain = data.optString("error") in setOf("busy", "invalid")
            pending = null
            if (data.optString("error") == "forbidden") {
                unreadBeforeDisconnect = emptySet()
                notices.reset(context)
            }
            state.value = if (retain) s.copy(busy = false, loading = false, error = reason)
            else s.copy(online = !offline, busy = false, loading = false, error = reason,
                jobs = emptyList(), threads = emptyList(), owner = false, decisions = emptySet(),
                unread = if (data.optString("error") == "forbidden") emptySet() else s.unread)
            if (mutation && data.optString("error") == "unknown") draft = ""
            return
        }
        if (data.optBoolean("unchanged")) {
            if (opened && Controls.visible && s.thread in s.unread && s.jobs.isNotEmpty()) {
                notices.dismiss(context, s.thread)
                state.value = s.copy(unread = s.unread - s.thread)
            }
            return
        }
        val owner = data.optBoolean("owner")
        val changed = lastRole != null && owner != lastRole
        lastRole = owner
        if (changed) {
            unreadBeforeDisconnect = emptySet()
            interruption = ""
            pending = null
            draft = ""
            resumeThread = ""
            notices.reset(context)
        }
        val base = if (changed) AgentState(available = true, scope = scope) else s
        val showThread = opened && data.optString("thread") == base.thread && base.thread.isNotEmpty()
        if (showThread) draft = ""
        val visible = if (showThread && Controls.visible) base.thread else ""
        val rows = data.rows("notices")
        val unseen = notices.update(context, rows, visible, base.unread)
        known = if (showThread || (!opened && query.optString("action") == "sync") ||
            (opened && (base.thread.isEmpty() || base.thread == draft) && query.optString("action") == "list"))
            data.optString("known") else ""
        val problem = when {
            interruption.isNotEmpty() -> interruption
            mutation || !base.online -> ""
            else -> base.error
        }
        interruption = ""
        state.value = base.copy(online = true, owner = owner, unread = unseen, error = problem,
            decisions = rows.filter { it.optString("type") == "approval" }.map { it.getString("thread") }.toSet(),
            loading = base.loading && !showThread && !(base.thread.isEmpty() && data.has("threads")),
            busy = pending != null, jobs = if (showThread) data.rows("jobs") else base.jobs,
            threads = if (opened && data.has("threads")) data.rows("threads") else base.threads,
            models = if (opened && data.has("models")) data.rows("models") else base.models,
            truncated = if (showThread) data.optBoolean("truncated") else base.truncated)
    }
}
