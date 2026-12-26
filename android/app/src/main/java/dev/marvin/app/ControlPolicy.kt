package dev.marvin.app

internal const val LAUNCH = "android_launch_app"
internal const val VOLUME = "android_set_volume"
internal const val BRIGHTNESS = "android_set_brightness"
internal const val FLASHLIGHT = "android_set_flashlight"
internal const val ALARM = "android_set_alarm"
internal const val TIMER = "android_set_timer"
internal const val FIND = "android_find_device"
internal const val APP_ACTIONS = "android_get_app_actions"
internal const val RUN_APP = "android_run_app_action"
internal const val OPEN_URL = "android_open_url"
internal const val SETTINGS = "android_open_settings"
internal const val NAVIGATE = "android_navigate_app"
internal val appControls = setOf(LAUNCH, RUN_APP, OPEN_URL, NAVIGATE)
internal val controlLabels = linkedMapOf(
    VOLUME to "Громкость мультимедиа", LAUNCH to "Запуск приложений",
    BRIGHTNESS to "Яркость экрана", FLASHLIGHT to "Фонарик",
    ALARM to "Будильники", TIMER to "Таймеры", FIND to "Поиск устройства",
    RUN_APP to "Поиск и воспроизведение", OPEN_URL to "Ссылки HTTPS",
    SETTINGS to "Разделы настроек", NAVIGATE to "Навигация в приложениях"
)
// Only named device controls are eligible. Never include receipts or unrelated catalogue entries.
internal fun sessionActions(available: Set<String>, permanentFinder: Boolean): Set<String> =
    controlLabels.keys.filterTo(linkedSetOf()) { it in available && !(it == FIND && permanentFinder) }

internal val foregroundTools = setOf(LAUNCH, ALARM, TIMER, RUN_APP, OPEN_URL, SETTINGS)
internal const val APPROVAL = "awaiting_approval"
internal const val FOREGROUND = "awaiting_foreground"
internal const val APPROVED = "approved"
internal const val SESSION_MS = 7200000L

internal fun timerDuration(seconds: Int) = listOf(seconds / 3600 to "ч", seconds / 60 % 60 to "мин",
    seconds % 60 to "с").filter { it.first > 0 }.joinToString(" ") { (n, unit) -> "$n $unit" }

internal fun clockTime(hour: Int, minute: Int): String {
    require(hour in 0..23 && minute in 0..59)
    return hour.toString().padStart(2, '0') + ":" + minute.toString().padStart(2, '0')
}

internal const val REQUEST_SHARE = "android_request_share"
internal const val COLLECT_SHARE = "android_collect_share"
internal const val INSERT_TEXT = "android_prepare_text"
internal const val DRAFT_SMS = "android_compose_message"
internal const val CREATE_NOTE = "android_create_note"
internal const val DRAFT_EVENT = "android_prepare_calendar_event"
internal const val READY = "ready"
internal val personalTools = setOf(REQUEST_SHARE, COLLECT_SHARE, INSERT_TEXT, DRAFT_SMS, CREATE_NOTE, DRAFT_EVENT)

// In-memory payload of one pending command only. Never returned in operation history.
internal class PersonalInput(val token: String = "", val text: String = "", val title: String = "",
                             val location: String = "", val start: Long = 0, val end: Long = 0) {
    val code get() = token.take(6).uppercase()
}
internal data class ControlPlan(val id: String, val tool: String, val target: String, val title: String,
                                val component: String = "", val installed: Long = 0, val label: String = "",
                                val action: String = "", val window: Int = -1,
                                val inputDigest: String = label.toByteArray().digest().hex(),
                                val personal: PersonalInput? = null)
internal data class ControlResult(val status: String, val reason: String = "", val actual: Int? = null)
internal data class Command(val plan: ControlPlan, val until: Long, val result: ControlResult,
                            val delegated: Boolean = false, val permanent: Boolean = false) {
    val waiting get() = result.status in setOf(APPROVAL, FOREGROUND, APPROVED, READY)
}
internal data class ControlState(val key: String = "", val enabled: Boolean = false,
                                 val actions: Set<String> = emptySet(), val until: Long = 0,
                                 val recent: List<Command> = emptyList(), val finder: Boolean = false,
                                 val apps: Map<String, Long> = emptyMap()) {
    fun permits(plan: ControlPlan): Boolean = plan.tool !in appControls || apps[plan.target] == plan.installed
    fun eligible(available: Set<String>) = sessionActions(available, finder).filterTo(linkedSetOf()) {
        it !in appControls || apps.isNotEmpty()
    }
    val pending get() = recent.firstOrNull { it.waiting }
    fun expire(now: Long): ControlState {
        val current = if (actions.isNotEmpty() && now >= until) copy(actions = emptySet(), until = 0) else this
        val command = current.pending ?: return current
        return when {
            now >= command.until -> current.finish(command, ControlResult("expired"))
            command.permanent && !finder -> current.finish(command, ControlResult("cancelled", "access_ended"))
            command.delegated && command.plan.tool !in current.actions ->
                current.finish(command, ControlResult("cancelled", "session_ended"))
            else -> current
        }
    }

    fun finish(command: Command, result: ControlResult): ControlState =
        copy(recent = recent.map { if (it == command) {
            val next = command.copy(result = result)
            if (next.waiting) next else next.copy(plan = next.plan.copy(label = "", personal = null))
        } else it })

    fun session(selected: Set<String>, now: Long): ControlState {
        require(enabled && controlLabels.keys.containsAll(selected))
        val stopped = copy(actions = emptySet(), until = 0).expire(now)
        return if (selected.isEmpty()) stopped else stopped.copy(actions = selected.toSet(), until = now + SESSION_MS)
    }

    fun request(plan: ControlPlan, visible: Boolean, now: Long): ControlState {
        require(enabled && pending == null && recent.none { it.plan.id == plan.id })
        val permanent = finder && plan.tool == FIND
        val delegated = !permanent && plan.tool !in personalTools && now < until && plan.tool in actions && permits(plan)
        val status = when {
            !delegated && !permanent -> APPROVAL
            plan.tool in foregroundTools && !visible -> FOREGROUND
            else -> APPROVED
        }
        val deadline = now + if (plan.tool == NAVIGATE) 30000L else 300000L
        val end = if (delegated) minOf(until, deadline) else deadline
        return copy(recent = listOf(Command(plan, end, ControlResult(status), delegated, permanent)) + recent.take(49))
    }
}
