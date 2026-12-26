package dev.marvin.app

import android.annotation.SuppressLint
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ComponentName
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
    private const val GET = "operations_get"
    private const val LIST = "operations_list"
    private const val CANCEL = "operations_cancel"
    val state = MutableStateFlow(ControlState())
    @Volatile var visible = false
    private val descriptions = mapOf(
        LAUNCH to "Request opening one launcher app by package_name from android_list_apps. Use a fresh operation_id. Await local approval or foreground. Launch submission is not proof of display.",
        VOLUME to "Request media volume percent (integer 0..100). Use a fresh operation_id. Check actual_percent and status. Never retry a lost effect with a new ID.",
        GET to "Read this Android operation by operation_id. Up to 50 receipts in this connection. Unknown after disconnect. Do not retry an unknown effect.",
        LIST to "Read recent Android operations in this connection. Optional cursor and limit (1..25).",
        CANCEL to "Cancel a pending Android operation by operation_id. Completed actions are not undone."
    )
    val names = descriptions.keys

    fun available(context: Context, key: String): Map<String, String> {
        val s = state.value
        if (!s.enabled || s.key != key || key.isEmpty() || Inbox.state.value.scope != key) return emptyMap()
        return if (AppTools.sharing(context, key)) descriptions else descriptions - LAUNCH
    }

    fun definition(name: String): JSONObject {
        val required = JSONArray().put("profile_id")
        val string = obj("type" to "string", "description" to "Owner profile_id from marvin_list_devices")
        fun number(low: Int, high: Int) = obj("type" to "integer", "minimum" to low, "maximum" to high)
        val fields = obj("profile_id" to string)
        if (name != LIST) {
            fields.put("operation_id", obj("type" to "string", "pattern" to "^[a-zA-Z0-9_-]{8,64}$"))
            required.put("operation_id")
        }
        when (name) {
            VOLUME -> { fields.put("percent", number(0, 100)); required.put("percent") }
            LAUNCH -> { fields.put("package_name", obj("type" to "string", "pattern" to "^[A-Za-z0-9_.]{1,255}$")); required.put("package_name") }
            LIST -> fields.put("limit", number(1, 25)).put("cursor", number(0, 50))
        }
        return obj("name" to name, "description" to descriptions.getValue(name), "grant" to "operations",
            "read" to (name == GET || name == LIST),
            "schema" to obj("type" to "object", "properties" to fields, "required" to required,
                "additionalProperties" to false))
    }

    private fun unlocked(context: Context) = !context.getSystemService(KeyguardManager::class.java).isKeyguardLocked

    private fun publish(context: Context, next: ControlState) {
        val previous = state.value.pending
        state.value = next
        if (previous != next.pending) runCatching { notify(context, next.pending) }
    }

    @Synchronized fun bind(context: Context, key: String) {
        val s = state.value
        if (s.key != key) {
            val owner = context.prefs().getString(OWNER, null)
            if (owner != null && key.isNotEmpty() && owner != key) context.prefs().edit { remove(OWNER) }
            publish(context, ControlState(key, key.isNotEmpty() && owner == key))
        }
        val current = state.value
        if (!current.enabled) return
        val next = current.expire(SystemClock.elapsedRealtime())
        if (current != next) publish(context, next)
        if (!AppTools.sharing(context, key)) withdrawLaunch(context, key)
    }

    @Synchronized fun withdrawLaunch(context: Context, key: String) {
        val s = state.value
        if (s.key != key || LAUNCH !in s.actions && s.pending?.plan?.tool != LAUNCH) return
        val allowed = s.actions - LAUNCH
        var next = s.copy(actions = allowed, until = if (allowed.isEmpty()) 0 else s.until)
        s.pending?.takeIf { it.plan.tool == LAUNCH }?.let {
            next = next.finish(it, ControlResult("cancelled", "app_access_revoked"))
        }
        publish(context, next)
    }

    private fun local(context: Context, key: String) = key.isNotEmpty() && state.value.key == key &&
        Inbox.state.value.scope == key && visible && unlocked(context) && context.prefs().getBoolean("enabled", false)

    @Synchronized fun enable(context: Context, key: String, on: Boolean) {
        if (!local(context, key)) return
        context.prefs().edit { putString(OWNER, key.takeIf { on }) }
        publish(context, ControlState(key, on))
    }

    @Synchronized fun session(context: Context, key: String, selected: Set<String>) {
        if (!local(context, key) || !state.value.enabled || !available(context, key).keys.containsAll(selected)) return
        publish(context, state.value.session(selected, SystemClock.elapsedRealtime()))
    }

    @Synchronized fun decide(context: Context, key: String, expected: Command, allow: Boolean, twoHours: Boolean) {
        val now = SystemClock.elapsedRealtime()
        var s = state.value.expire(now)
        if (!local(context, key) || s.pending != expected || expected.result.status == APPROVED) return
        if (allow && expected.plan.tool !in available(context, key)) return
        if (allow && twoHours && s.actions.isEmpty() && !expected.delegated) {
            s = s.session(setOf(expected.plan.tool), now)
            s = s.copy(recent = s.recent.map { if (it == expected) it.copy(delegated = true) else it })
        }
        publish(context, s.finish(requireNotNull(s.pending), ControlResult(if (allow) APPROVED else "denied")))
    }

    private fun invalid(): Nothing = throw AppRequestError("invalid_argument")
    private fun missing(): Nothing = throw AppRequestError("source_unavailable")

    private fun plan(context: Context, id: String, tool: String, target: String): ControlPlan {
        if (tool == VOLUME) return ControlPlan(id, tool, target, "Громкость мультимедиа · $target%")
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(target)
        val pm = context.packageManager
        val match = pm.queryIntentActivities(intent, 0).firstOrNull {
            it.activityInfo.packageName == target && it.activityInfo.exported && it.activityInfo.enabled &&
                it.activityInfo.applicationInfo.enabled
        } ?: missing()
        val title = match.loadLabel(pm).toString().filterNot(Char::isISOControl).take(80)
        return ControlPlan(id, tool, target, "Открыть " + title, match.activityInfo.name,
            pm.getPackageInfo(target, 0).lastUpdateTime)
    }

    // Only the authenticated poll worker performs effects, including after a local decision.
    @Synchronized fun execute(context: Context, key: String) {
        val s = state.value.expire(SystemClock.elapsedRealtime())
        val command = s.pending?.takeIf { it.result.status == APPROVED } ?: return
        val plan = command.plan
        fun valid(): Boolean {
            val now = SystemClock.elapsedRealtime()
            return context.prefs().getBoolean("enabled", false) && plan.tool in available(context, key) &&
                command.until > now && (!command.delegated || s.until > now && plan.tool in s.actions)
        }
        val result = try {
            when {
                !valid() -> ControlResult("cancelled", "access_ended")
                plan.tool == LAUNCH -> {
                    val current = plan(context, plan.id, LAUNCH, plan.target)
                    when {
                        current != plan -> ControlResult("failed", "app_changed")
                        !valid() -> ControlResult("cancelled", "access_ended")
                        !visible || !unlocked(context) -> ControlResult(FOREGROUND)
                        else -> {
                            context.startActivity(Intent.makeMainActivity(ComponentName(plan.target, plan.component))
                                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                            ControlResult("submitted", "display_unverified")
                        }
                    }
                }
                else -> {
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
        "remaining_seconds" to if (waiting) ((until - SystemClock.elapsedRealtime()).coerceAtLeast(0) / 1000) else 0)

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
        val id = args.opt("operation_id") as? String ?: invalid()
        if (!id.matches(Regex("[a-zA-Z0-9_-]{8,64}"))) invalid()
        val old = s.recent.find { it.plan.id == id }
        if (name == GET || name == CANCEL) {
            if (old == null) missing()
            if (name == GET || !old.waiting) return old.receipt()
            val next = s.finish(old, ControlResult("cancelled"))
            publish(context, next)
            return next.recent.first().receipt()
        }
        val target = if (name == VOLUME) number("percent", 0..100, -1).toString()
            else (args.opt("package_name") as? String)?.takeIf { it.matches(Regex("[A-Za-z0-9_.]{1,255}")) } ?: invalid()
        if (old != null) {
            if (old.plan.tool != name || old.plan.target != target) invalid()
            return old.receipt()
        }
        if (s.pending != null) throw AppRequestError("busy")
        val plan = plan(context, id, name, target)
        publish(context, s.request(plan, visible && unlocked(context), SystemClock.elapsedRealtime()))
        execute(context, key)
        return state.value.recent.first().receipt()
    }

    @SuppressLint("MissingPermission")
    private fun notify(context: Context, command: Command?) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (command == null || command.result.status == APPROVED) {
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
