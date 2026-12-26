package dev.marvin.app

import android.annotation.SuppressLint
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.media.AudioManager
import android.os.SystemClock
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.roundToInt

internal object Controls {
    private const val OWNER = "control.owner"
    private const val NOTICE = 6
    private const val APPS = "control.apps"
    private const val FINDER = "control.finder"
    private const val GET = "operations_get"
    private const val LIST = "operations_list"
    private const val CANCEL = "operations_cancel"
    val state = MutableStateFlow(ControlState())
    @Volatile var visible = false
    private val descriptions = PersonalTools.descriptions + mapOf(
        LAUNCH to "Request opening one launcher app by package_name from android_list_apps. Use a fresh operation_id. Await local approval or foreground. Launch submission is not proof of display.",
        VOLUME to "Request media volume percent (integer 0..100). Use a fresh operation_id. Check actual_percent and status. Never retry a lost effect with a new ID.",
        BRIGHTNESS to "Set display brightness percent (1..100, disables automatic brightness) OR automatic=true to restore adaptive mode. Requires Android write settings access. Use a fresh operation_id.",
        FLASHLIGHT to "Turn the rear torch on or off using enabled (boolean). Use a fresh operation_id. No camera capture.",
        ALARM to "Request a one-off alarm at hour and minute in device local 24-hour time. Optional label. Use a fresh operation_id. Submitted does not confirm the clock saved it. Never repeat a lost effect.",
        TIMER to "Request a timer for seconds (1..86400). Optional label. Use a fresh operation_id. Submitted does not confirm the clock started it. Never repeat a lost effect.",
        FIND to "Play an alarm sound for up to 30 seconds without changing volume or reading location. Use a fresh operation_id. Use operations_cancel with that ID to silence it. Playback does not guarantee audibility.",
        APP_ACTIONS to "Check supported actions and session scope for a launcher package from android_list_apps. Optional public HTTPS url to check handling. Local discovery only. No screen data.",
        RUN_APP to "Send query to package_name using one action from android_get_app_actions. play_from_search can start playback. Submitted is not proof of results. Use a fresh operation_id.",
        OPEN_URL to "Open a public HTTPS url in one specific launcher app. Check handles_url using android_get_app_actions. No fallback. Use a fresh operation_id. Submitted does not confirm display.",
        SETTINGS to "Open one Android settings section for the owner. Does not change settings. Use a fresh operation_id.",
        NAVIGATE to "One step in the foreground app selected on the phone. Use package_name and a fresh operation_id. Requires an unlocked single app window. No text, clicks or screenshots. Never retry a lost effect.",
        GET to "Read this Android operation by operation_id. Up to 50 receipts in this connection. Unknown after disconnect. Do not retry an unknown effect.",
        LIST to "Read recent Android operations in this connection. Optional cursor and limit (1..25).",
        CANCEL to "Cancel a pending Android operation or silence an active find-device signal by operation_id. Other completed actions are not undone."
    )
    val names = descriptions.keys + ScreenLab.descriptions.keys

    fun available(context: Context, key: String): Map<String, String> {
        val s = state.value
        if (!s.enabled || s.key != key || key.isEmpty() || Inbox.state.value.scope != key) return emptyMap()
        val lab = ScreenLab.offered(key)
        return lab + descriptions.filterKeys { tool ->
            when (tool) {
                NAVIGATE -> s.apps.isNotEmpty() && AppTools.sharing(context, key) && AppNavigation.live != null
                APP_ACTIONS, LAUNCH, OPEN_URL, RUN_APP -> AppTools.sharing(context, key)
                BRIGHTNESS -> context.canSetBrightness()
                FLASHLIGHT -> context.hasFlash()
                ALARM, TIMER -> context.clockHandler(tool) != null
                else -> true
            }
        }
    }

    fun definition(name: String): JSONObject {
        if (name in personalTools) return PersonalTools.definition(name)
        if (name in ScreenLab.descriptions) return ScreenLab.definition(name)
        val required = JSONArray().put("profile_id")
        val string = obj("type" to "string", "description" to "Owner profile_id from marvin_list_devices")
        fun number(low: Int, high: Int) = obj("type" to "integer", "minimum" to low, "maximum" to high)
        val fields = obj("profile_id" to string)
        if (name != LIST && name != APP_ACTIONS) {
            fields.put("operation_id", obj("type" to "string", "pattern" to "^[a-zA-Z0-9_-]{8,64}$"))
            required.put("operation_id")
        }
        when (name) {
            VOLUME -> { fields.put("percent", number(0, 100)); required.put("percent") }
            LAUNCH, RUN_APP, OPEN_URL, APP_ACTIONS, NAVIGATE -> {
                fields.put("package_name", obj("type" to "string", "pattern" to "^[A-Za-z0-9_.]{1,255}$"))
                required.put("package_name")
                if (name == RUN_APP || name == NAVIGATE) {
                    val actions = if (name == RUN_APP) appActions.keys else navigationActions.keys
                    fields.put("action", obj("type" to "string", "enum" to JSONArray(actions.toList())))
                    required.put("action")
                }
                if (name == RUN_APP) {
                    fields.put("query", obj("type" to "string", "minLength" to 1, "maxLength" to 240))
                    required.put("query")
                }
                if (name == APP_ACTIONS || name == OPEN_URL) {
                    fields.put("url", obj("type" to "string", "pattern" to "^https://", "maxLength" to 1024))
                    if (name == OPEN_URL) required.put("url")
                }
            }
            SETTINGS -> {
                fields.put("section", obj("type" to "string", "enum" to JSONArray(settingsSections.keys.toList())))
                required.put("section")
            }
            BRIGHTNESS -> fields.put("percent", number(1, 100)).put("automatic", obj("const" to true))
            FLASHLIGHT -> { fields.put("enabled", obj("type" to "boolean")); required.put("enabled") }
            ALARM, TIMER -> {
                fields.put("label", obj("type" to "string", "minLength" to 1, "maxLength" to 60))
                if (name == ALARM) {
                    fields.put("hour", number(0, 23)).put("minute", number(0, 59))
                    required.put("hour").put("minute")
                } else {
                    fields.put("seconds", number(1, 86400))
                    required.put("seconds")
                }
            }
            LIST -> fields.put("limit", number(1, 25)).put("cursor", number(0, 50))
        }
        val schema = obj("type" to "object", "properties" to fields, "required" to required,
            "additionalProperties" to false)
        if (name == BRIGHTNESS) schema.put("oneOf", JSONArray(listOf("percent", "automatic").map {
            obj("required" to JSONArray().put(it))
        }))
        return obj("name" to name, "description" to descriptions.getValue(name), "grant" to "operations",
            "read" to (name == GET || name == LIST || name == APP_ACTIONS), "schema" to schema)
    }

    private fun unlocked(context: Context) = !context.getSystemService(KeyguardManager::class.java).isKeyguardLocked

    private fun publish(context: Context, next: ControlState) {
        val previous = state.value.pending
        state.value = next
        if (previous != next.pending) runCatching { notify(context, next.pending) }
    }

    @Synchronized fun bind(context: Context, key: String) {
        val s = state.value
        Finder.checkTime(context)
        if (s.key != key) {
            ScreenLab.close()
            Finder.stop(context)
            val prefs = context.prefs()
            val owner = prefs.getString(OWNER, null)
            if (owner != null && key.isNotEmpty() && owner != key) prefs.edit { remove(OWNER); remove(FINDER); remove(APPS) }
            val enabled = key.isNotEmpty() && owner == key
            val apps = if (enabled && AppTools.sharing(context, key))
                prefs.getStringSet(APPS, emptySet()).orEmpty().mapNotNull { item ->
                    item.substringAfter('/').toLongOrNull()?.let { item.substringBefore('/') to it }
                }.toMap() else emptyMap()
            publish(context, ControlState(key, enabled, finder = enabled && prefs.getString(FINDER, null) == key, apps = apps))
        }
        val current = state.value
        if (!current.enabled) return
        val expired = current.expire(SystemClock.elapsedRealtime())
        val pending = expired.pending
        val next = if (pending != null && pending.result.status == READY && !unlocked(context))
            expired.finish(pending, ControlResult("cancelled", "screen_locked")) else expired
        if (current != next) publish(context, next)
        if (next.actions.isEmpty() && next.pending == null) return
        val enabled = available(context, key)
        val unavailable = (next.actions + listOfNotNull(next.pending?.plan?.tool)) - enabled.keys
        unavailable.forEach { withdraw(context, key, it) }
    }

    @Synchronized fun withdraw(context: Context, key: String, tool: String) {
        val s = state.value
        if (s.key != key || tool !in s.actions && s.pending?.plan?.tool != tool) return
        val allowed = s.actions - tool
        var next = s.copy(actions = allowed, until = if (allowed.isEmpty()) 0 else s.until)
        s.pending?.takeIf { it.plan.tool == tool }?.let {
            next = next.finish(it, ControlResult("cancelled", "access_revoked"))
        }
        publish(context, next)
    }

    private fun local(context: Context, key: String) = key.isNotEmpty() && state.value.key == key &&
        Inbox.state.value.scope == key && visible && unlocked(context) && context.prefs().getBoolean("enabled", false)

    @Synchronized fun enable(context: Context, key: String, on: Boolean) {
        if (!local(context, key)) return
        context.prefs().edit {
            putString(OWNER, key.takeIf { on })
            if (!on) { remove(FINDER); remove(APPS) }
        }
        if (!on) ScreenLab.close()
        if (!on) Finder.stop(context)
        publish(context, ControlState(key, on))
    }

    @Synchronized fun chooseApps(context: Context, key: String, apps: Map<String, Long>) {
        val s = state.value
        if (!local(context, key) || !s.enabled || s.pending != null || s.actions.isNotEmpty() ||
            !AppTools.sharing(context, key)) return
        context.prefs().edit { putStringSet(APPS, apps.map { it.key + "/" + it.value }.toSet()) }
        publish(context, s.copy(apps = apps.toMap()))
    }

    @Synchronized fun clearApps(context: Context, key: String) {
        context.prefs().edit { remove(APPS) }
        if (state.value.key != key) return
        appControls.forEach { withdraw(context, key, it) }
        publish(context, state.value.copy(apps = emptyMap()))
    }

    @Synchronized fun navigationChoice(context: Context, expected: Command, allow: Boolean) {
        val s = state.value.expire(SystemClock.elapsedRealtime())
        if (!s.enabled || s.pending != expected || expected.plan.tool != NAVIGATE ||
            expected.result.status != APPROVAL || s.key != Inbox.state.value.scope) return
        publish(context, s.finish(expected, ControlResult(if (allow) APPROVED else "denied")))
    }

    @Synchronized fun stopFromIndicator(context: Context, key: String) {
        val s = state.value
        if (s.key != key || NAVIGATE !in s.actions) return
        Finder.stop(context)
        publish(context, s.session(emptySet(), SystemClock.elapsedRealtime()))
    }

    @Synchronized fun allowFinder(context: Context, key: String, on: Boolean) {
        val s = state.value
        if (!local(context, key) || !s.enabled) return
        context.prefs().edit { putString(FINDER, key.takeIf { on }) }
        if (!on) Finder.stop(context)
        publish(context, s.copy(finder = on))
    }

    @Synchronized fun session(context: Context, key: String, selected: Set<String>) {
        if (!local(context, key) || !state.value.enabled || (selected.isNotEmpty() && state.value.pending != null) ||
            !state.value.eligible(available(context, key).keys).containsAll(selected)) return
        if (selected.isEmpty() && FIND in state.value.actions) Finder.stop(context)
        publish(context, state.value.session(selected, SystemClock.elapsedRealtime()))
    }

    @Synchronized fun decide(context: Context, key: String, expected: Command, allow: Boolean, selected: Set<String>) {
        val now = SystemClock.elapsedRealtime()
        var s = state.value.expire(now)
        if (!local(context, key) || s.pending != expected || expected.result.status == APPROVED) return
        val available = available(context, key).keys
        if (allow && (expected.plan.tool !in available || expected.plan.tool == NAVIGATE || expected.plan.tool in personalTools)) return
        if (allow && selected.isNotEmpty()) {
            if (expected.delegated || expected.plan.tool !in selected ||
                !s.permits(expected.plan) || !s.eligible(available).containsAll(selected)) return
            s = s.session(selected, now)
            s = s.copy(recent = s.recent.map { if (it == expected) it.copy(delegated = true) else it })
        }
        publish(context, s.finish(requireNotNull(s.pending), ControlResult(if (allow) APPROVED else "denied")))
    }

    private fun invalid(): Nothing = throw AppRequestError("invalid_argument")
    private fun missing(): Nothing = throw AppRequestError("source_unavailable")

    private fun plan(context: Context, id: String, tool: String, target: String, label: String, action: String): ControlPlan {
        when (tool) {
            VOLUME -> return ControlPlan(id, tool, target, "Громкость мультимедиа · $target%")
            BRIGHTNESS -> return ControlPlan(id, tool, target, if (target == "auto") "Включить автояркость" else "Яркость экрана · $target%")
            FLASHLIGHT -> return ControlPlan(id, tool, target, if (target == "true") "Включить фонарик" else "Выключить фонарик")
            FIND -> return ControlPlan(id, tool, target, "Сигнал поиска · 30 секунд")
            ALARM, TIMER -> return context.clockPlan(id, tool, target, label)
            LAUNCH, RUN_APP, OPEN_URL, SETTINGS, NAVIGATE -> return context.appPlan(id, tool, target, label, action)
            else -> invalid()
        }
    }

    // Session commands run on the authenticated poll worker. Personal previews never enter this path.
    @Synchronized fun execute(context: Context, key: String) {
        val s = state.value.expire(SystemClock.elapsedRealtime())
        val command = s.pending?.takeIf { it.result.status == APPROVED } ?: return
        val plan = command.plan
        fun valid(): Boolean {
            val now = SystemClock.elapsedRealtime()
            return context.prefs().getBoolean("enabled", false) && plan.tool in available(context, key) &&
                (!command.delegated || s.permits(plan)) &&
                command.until > now && (!command.permanent || s.finder) && (!command.delegated || s.until > now && plan.tool in s.actions)
        }
        val result = try {
            when {
                !valid() -> ControlResult("cancelled", "access_ended")
                plan.tool == BRIGHTNESS -> context.setBrightness(plan.target, ::valid)
                plan.tool == FLASHLIGHT -> context.setFlashlight(plan.target.toBooleanStrict(), ::valid)
                plan.tool == FIND -> Finder.ring(context, plan.id, ::valid)
                plan.tool == NAVIGATE -> AppNavigation.live?.perform(plan, ::valid)
                    ?: ControlResult("cancelled", "access_ended")
                plan.tool in foregroundTools -> {
                    val current = plan(context, plan.id, plan.tool, plan.target, plan.label, plan.action)
                    when {
                        current != plan -> ControlResult("failed", "app_changed")
                        !valid() -> ControlResult("cancelled", "access_ended")
                        !visible || !unlocked(context) -> ControlResult(FOREGROUND)
                        plan.tool == ALARM || plan.tool == TIMER -> {
                            context.startActivity(plan.clockIntent())
                            ControlResult("submitted", "clock_unverified")
                        }
                        else -> {
                            context.startActivity(plan.intentForApp())
                            ControlResult("submitted", "display_unverified")
                        }
                    }
                }
                plan.tool == VOLUME -> {
                    val audio = context.getSystemService(AudioManager::class.java)
                    val stream = AudioManager.STREAM_MUSIC
                    val max = audio.getStreamMaxVolume(stream)
                    val level = (max * plan.target.toInt() / 100.0).roundToInt()
                    when {
                        audio.isVolumeFixed || max <= 0 -> ControlResult("failed", "fixed_volume")
                        !valid() -> ControlResult("cancelled", "access_ended")
                        else -> {
                            audio.setStreamVolume(stream, level, 0)
                            val actual = audio.getStreamVolume(stream)
                            val percent = (100.0 * actual / max).roundToInt()
                            if (actual == level) ControlResult("succeeded", actual = percent)
                            else ControlResult("needs_review", "volume_not_confirmed", percent)
                        }
                    }
                }
                else -> ControlResult("failed", "unsupported")
            }
        } catch (_: SecurityException) {
            ControlResult("failed", "android_denied")
        } catch (_: Exception) {
            ControlResult("needs_review", "result_unknown")
        }
        publish(context, s.finish(command, result))
    }

    private fun Command.receipt() = obj("operation_id" to plan.id, "tool" to plan.tool,
        "status" to result.status, "reason" to result.reason, "actual_percent" to (result.actual ?: JSONObject.NULL),
        "ringing" to (plan.tool == FIND && Finder.current.value == plan.id),
        "remaining_seconds" to if (waiting) ((until - SystemClock.elapsedRealtime()).coerceAtLeast(0) / 1000) else 0)

    // Only the local, resumed preview can supply a selection or open an editor.
    @Synchronized fun personalChoice(context: androidx.activity.ComponentActivity, expected: Command,
                                     choice: String, data: String = "", open: () -> Unit = {}): Boolean {
        val s = state.value.expire(SystemClock.elapsedRealtime())
        val cmd = s.pending ?: return false
        if (cmd !== expected || cmd.plan.tool !in personalTools || s.key.isEmpty() || !s.enabled ||
            Inbox.state.value.scope != s.key || !context.prefs().getBoolean("enabled", false) ||
            context.prefs().getString("device", null) != s.key.substringBefore('/') ||
            !context.lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED) ||
            context.isFinishing || !unlocked(context)) return false
        val details = cmd.plan.personal ?: return false
        val updated = when (choice) {
            "deny" -> s.finish(cmd, ControlResult(if (cmd.result.status == READY) "cancelled" else "denied"))
            "text", "image" -> {
                if (cmd.plan.tool != REQUEST_SHARE || cmd.plan.target != choice || cmd.result.status != APPROVAL ||
                    (choice == "text" && !validPersonalText(data)) ||
                    (choice == "image" && data.length !in 1..1600000)) return false
                val accepted = cmd.copy(result = ControlResult(READY), plan = cmd.plan.copy(
                    personal = PersonalInput(token = details.token, text = data)))
                s.copy(recent = s.recent.map { if (it === cmd) accepted else it })
            }
            "editor" -> {
                if (cmd.plan.tool !in setOf(INSERT_TEXT, CREATE_NOTE, DRAFT_SMS, DRAFT_EVENT) ||
                    cmd.result.status != APPROVAL) return false
                try { open() } catch (_: android.content.ActivityNotFoundException) { return false }
                catch (_: SecurityException) { return false }
                s.finish(cmd, ControlResult("submitted", "editor_unverified"))
            }
            else -> return false
        }
        publish(context, updated)
        return true
    }

    private fun personalRequest(context: Context, s: ControlState, name: String, args: JSONObject, operation: String,
                                old: Command?): JSONObject {
        if (name == COLLECT_SHARE) {
            val token = args.opt("collection_token") as? String ?: invalid()
            if (!token.matches(Regex("[0-9a-f]{32}"))) invalid()
            if (old == null || old.plan.tool != REQUEST_SHARE || !old.waiting ||
                old.plan.personal?.token != token || !unlocked(context)) throw AppRequestError("permission_denied")
            if (old.result.status != READY) return old.receipt()
            val next = s.finish(old, ControlResult("succeeded", "collected"))
            publish(context, next)
            val receipt = next.recent.first { it.plan.id == operation }.receipt()
            return receipt.put("kind", old.plan.target).put("untrusted", true)
                .put(if (old.plan.target == "image") "_jpeg" else "text", old.plan.personal.text)
        }
        val plan = PersonalTools.prepare(name, operation, args)
        if (old != null) {
            if (old.plan.tool != name || old.plan.inputDigest != plan.inputDigest) invalid()
            // The token is returned to the creating call only, never on a replay or in a receipt.
            return old.receipt()
        }
        if (s.pending != null) throw AppRequestError("busy")
        val next = s.request(plan, false, SystemClock.elapsedRealtime())
        publish(context, next)
        val response = requireNotNull(next.pending).receipt()
        if (name == REQUEST_SHARE) {
            val details = requireNotNull(plan.personal)
            response.put("collection_token", details.token).put("check_code", details.code)
        }
        return response
    }

    @Synchronized fun priorStep(key: String, plan: ControlPlan): JSONObject? {
        val s = state.value
        if (!s.enabled || s.key != key || key.isEmpty()) throw AppRequestError("permission_denied")
        val existing = s.recent.find { it.plan.id == plan.id } ?: return null
        if (existing.plan != plan) invalid()
        return existing.receipt()
    }

    @Synchronized fun recordStep(key: String, plan: ControlPlan, result: ControlResult): JSONObject {
        val s = state.value
        priorStep(key, plan)?.let { return it }
        val step = Command(plan, 0, result)
        state.value = s.copy(recent = listOf(step) + s.recent.take(49))
        return step.receipt()
    }

    @Synchronized fun handle(context: Context, key: String, name: String, args: JSONObject): JSONObject {
        if (name !in available(context, key) || args.opt("profile_id") != key.split('/')[1])
            throw AppRequestError("permission_denied")
        val fields = definition(name).getJSONObject("schema").getJSONObject("properties")
        if (args.keys().asSequence().any { !fields.has(it) }) invalid()
        fun number(field: String, range: IntRange, default: Int): Int {
            val n = if (args.has(field)) args.opt(field) as? Int ?: invalid() else default
            return n.takeIf { it in range } ?: invalid()
        }
        val s = state.value.expire(SystemClock.elapsedRealtime())
        if (name == LIST) {
            val start = number("cursor", 0..50, 0)
            val limit = number("limit", 1..25, 10)
            return obj("items" to JSONArray(s.recent.drop(start).take(limit).map { it.receipt() }),
                "next_cursor" to if (start + limit < s.recent.size) start + limit else JSONObject.NULL)
        }
        fun pkg() = (args.opt("package_name") as? String)?.takeIf { it.matches(Regex("[A-Za-z0-9_.]{1,255}")) } ?: invalid()
        fun url() = (args.opt("url") as? String)?.takeIf(::safeLink) ?: invalid()
        if (name == APP_ACTIONS) return context.appOptions(pkg(), if (args.has("url")) url() else "", s)
        val id = args.opt("operation_id") as? String ?: invalid()
        if (!id.matches(Regex("[a-zA-Z0-9_-]{8,64}"))) invalid()
        val old = s.recent.find { it.plan.id == id }
        if (name in personalTools) return personalRequest(context, s, name, args, id, old)
        if (name == GET || name == CANCEL) {
            if (old == null) missing()
            if (name == CANCEL && old.plan.tool == FIND && Finder.current.value == id) {
                Finder.stop(context, id)
                val stopped = s.finish(old, ControlResult("cancelled", "playback_stopped"))
                publish(context, stopped)
                return stopped.recent.first { it.plan.id == id }.receipt()
            }
            if (name == GET || !old.waiting) return old.receipt()
            val next = s.finish(old, ControlResult("cancelled"))
            publish(context, next)
            return next.recent.first { it.plan.id == id }.receipt()
        }
        val target = when (name) {
            VOLUME -> number("percent", 0..100, -1).toString()
            LAUNCH, RUN_APP, OPEN_URL, NAVIGATE -> pkg()
            SETTINGS -> ""
            BRIGHTNESS -> if (args.has("automatic")) {
                if (args.has("percent") || args.opt("automatic") != true) invalid()
                "auto"
            } else number("percent", 1..100, -1).toString()
            FLASHLIGHT -> (args.opt("enabled") as? Boolean ?: invalid()).toString()
            ALARM -> clockTime(number("hour", 0..23, -1), number("minute", 0..59, -1))
            TIMER -> number("seconds", 1..86400, -1).toString()
            FIND -> "ring"
            else -> invalid()
        }
        val action = when (name) {
            RUN_APP -> (args.opt("action") as? String)?.takeIf { it in appActions } ?: invalid()
            NAVIGATE -> (args.opt("action") as? String)?.takeIf { it in navigationActions } ?: invalid()
            SETTINGS -> (args.opt("section") as? String)?.takeIf { it in settingsSections } ?: invalid()
            OPEN_URL -> "https"
            else -> ""
        }
        val label = if (name == OPEN_URL) url() else if (name == RUN_APP)
            (args.opt("query") as? String)?.takeIf { validQuery(it, 240) } ?: invalid()
        else if (!args.has("label")) "" else (args.opt("label") as? String)?.takeIf {
            it.isNotBlank() && it.length <= 60 && it.none { ch -> ch.isISOControl() || ch.category == CharCategory.FORMAT }
        } ?: invalid()
        if (old != null) {
            if (old.plan.tool != name || old.plan.target != target || old.plan.inputDigest != label.toByteArray().digest().hex() ||
                old.plan.action.removeSuffix("_action") != action) invalid()
            return old.receipt()
        }
        if (s.pending != null) throw AppRequestError("busy")
        val plan = plan(context, id, name, target, label, action)
        publish(context, s.request(plan, visible && unlocked(context), SystemClock.elapsedRealtime()))
        execute(context, key)
        return state.value.recent.first().receipt()
    }

    @SuppressLint("MissingPermission")
    private fun notify(context: Context, command: Command?) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (command == null || command.result.status in setOf(APPROVED, READY) || command.plan.tool == NAVIGATE) {
            manager.cancel(NOTICE)
            return
        }
        if (!manager.areNotificationsEnabled()) return
        manager.createNotificationChannel(NotificationChannel("control", "Запросы управления", NotificationManager.IMPORTANCE_HIGH))
        val intent = Intent(context, Home::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        manager.notify(NOTICE, Notification.Builder(context, "control").setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Запрос от ChatGPT").setContentText("Откройте Marvin, чтобы проверить действие")
            .setContentIntent(PendingIntent.getActivity(context, NOTICE, intent, PendingIntent.FLAG_IMMUTABLE))
            .setAutoCancel(true).build())
    }
}
