package dev.marvin.app

internal const val LAUNCH = "android_launch_app"
internal const val VOLUME = "android_set_volume"
internal const val BRIGHTNESS = "android_set_brightness"
internal const val FLASHLIGHT = "android_set_flashlight"
internal const val ALARM = "android_set_alarm"
internal const val TIMER = "android_set_timer"
internal const val FIND = "android_find_device"
internal val controlLabels = linkedMapOf(
    VOLUME to "Громкость мультимедиа", LAUNCH to "Запуск приложений",
    BRIGHTNESS to "Яркость экрана", FLASHLIGHT to "Фонарик",
    ALARM to "Будильники", TIMER to "Таймеры", FIND to "Поиск устройства"
)
// Only named device controls are eligible. Never include receipts or unrelated catalogue entries.
internal fun sessionActions(available: Set<String>, permanentFinder: Boolean): Set<String> =
    controlLabels.keys.filterTo(linkedSetOf()) { it in available && !(it == FIND && permanentFinder) }

internal val foregroundTools = setOf(LAUNCH, ALARM, TIMER)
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

internal data class ControlPlan(val id: String, val tool: String, val target: String, val title: String,
                                val component: String = "", val installed: Long = 0, val label: String = "")
internal data class ControlResult(val status: String, val reason: String = "", val actual: Int? = null)
internal data class Command(val plan: ControlPlan, val until: Long, val result: ControlResult,
                            val delegated: Boolean = false, val permanent: Boolean = false) {
    val waiting get() = result.status in setOf(APPROVAL, FOREGROUND, APPROVED)
}
internal data class ControlState(val key: String = "", val enabled: Boolean = false,
                                 val actions: Set<String> = emptySet(), val until: Long = 0,
                                 val recent: List<Command> = emptyList(), val finder: Boolean = false) {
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
        copy(recent = recent.map { if (it == command) command.copy(result = result) else it })

    fun session(selected: Set<String>, now: Long): ControlState {
        require(enabled && controlLabels.keys.containsAll(selected))
        val stopped = copy(actions = emptySet(), until = 0).expire(now)
        return if (selected.isEmpty()) stopped else stopped.copy(actions = selected.toSet(), until = now + SESSION_MS)
    }

    fun request(plan: ControlPlan, visible: Boolean, now: Long): ControlState {
        require(enabled && pending == null && recent.none { it.plan.id == plan.id })
        val permanent = finder && plan.tool == FIND
        val delegated = !permanent && now < until && plan.tool in actions
        val status = when {
            !delegated && !permanent -> APPROVAL
            plan.tool in foregroundTools && !visible -> FOREGROUND
            else -> APPROVED
        }
        val end = if (delegated) minOf(until, now + 300000L) else now + 300000L
        return copy(recent = listOf(Command(plan, end, ControlResult(status), delegated, permanent)) + recent.take(49))
    }
}
