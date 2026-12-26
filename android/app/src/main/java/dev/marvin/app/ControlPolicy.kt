package dev.marvin.app

internal const val LAUNCH = "android_launch_app"
internal const val VOLUME = "android_set_volume"
internal const val APPROVAL = "awaiting_approval"
internal const val FOREGROUND = "awaiting_foreground"
internal const val APPROVED = "approved"
internal const val SESSION_MS = 7200000L

internal data class ControlPlan(val id: String, val tool: String, val target: String, val title: String,
                                val component: String = "", val installed: Long = 0)
internal data class ControlResult(val status: String, val reason: String = "", val actual: Int? = null)
internal data class Command(val plan: ControlPlan, val until: Long, val result: ControlResult,
                            val delegated: Boolean = false) {
    val waiting get() = result.status in setOf(APPROVAL, FOREGROUND, APPROVED)
}
internal data class ControlState(val key: String = "", val enabled: Boolean = false,
                                 val actions: Set<String> = emptySet(), val until: Long = 0,
                                 val recent: List<Command> = emptyList()) {
    val pending get() = recent.firstOrNull { it.waiting }
    fun expire(now: Long): ControlState {
        val current = if (actions.isNotEmpty() && now >= until) copy(actions = emptySet(), until = 0) else this
        val command = current.pending ?: return current
        return when {
            now >= command.until -> current.finish(command, ControlResult("expired"))
            command.delegated && command.plan.tool !in current.actions ->
                current.finish(command, ControlResult("cancelled", "session_ended"))
            else -> current
        }
    }

    fun finish(command: Command, result: ControlResult): ControlState =
        copy(recent = recent.map { if (it == command) command.copy(result = result) else it })

    fun session(selected: Set<String>, now: Long): ControlState {
        require(enabled && selected.all { it == VOLUME || it == LAUNCH })
        val stopped = copy(actions = emptySet(), until = 0).expire(now)
        return if (selected.isEmpty()) stopped else stopped.copy(actions = selected.toSet(), until = now + SESSION_MS)
    }

    fun request(plan: ControlPlan, visible: Boolean, now: Long): ControlState {
        require(enabled && pending == null && recent.none { it.plan.id == plan.id })
        val delegated = now < until && plan.tool in actions
        val status = when {
            !delegated -> APPROVAL
            plan.tool == LAUNCH && !visible -> FOREGROUND
            else -> APPROVED
        }
        val end = if (delegated) minOf(until, now + 300000L) else now + 300000L
        return copy(recent = listOf(Command(plan, end, ControlResult(status), delegated)) + recent.take(49))
    }
}
