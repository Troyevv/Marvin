package dev.marvin.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.SystemClock
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject

internal const val OPEN_ALERTS = "dev.marvin.app.ALERTS"
internal const val DEVICE_ALERTS = "alerts.devices"
internal const val TASK_ALERTS = "alerts.tasks"
internal data class AlertState(val key: String = "", val devices: Boolean = false, val jobs: Boolean = false,
                              val events: List<HomeEvent> = emptyList(), val unread: Int = 0)

internal object HomeAlerts {
    private const val NOTICE = 5
    private val rules = AlertRules()
    val state = MutableStateFlow(AlertState())

    fun readsJobs(key: String) = key.isNotEmpty() && state.value.let { it.key == key && it.jobs }

    @Synchronized fun bind(context: Context, key: String) {
        if (state.value.key == key) return
        val prefs = context.prefs()
        if (key.isNotEmpty() && listOf(DEVICE_ALERTS, TASK_ALERTS).any {
                prefs.contains(it) && prefs.getString(it, null) != key
            }) prefs.edit { remove(DEVICE_ALERTS); remove(TASK_ALERTS) }
        rules.retain(emptySet(), emptySet())
        state.value = AlertState(key, key.isNotEmpty() && prefs.getString(DEVICE_ALERTS, null) == key,
            key.isNotEmpty() && prefs.getString(TASK_ALERTS, null) == key)
        context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
    }

    @Synchronized fun change(context: Context, key: String, field: String, enabled: Boolean) {
        val current = state.value
        if (key.isEmpty() || key != current.key || key != Inbox.state.value.scope) return
        context.prefs().edit { putString(field, key.takeIf { enabled }) }
        state.value = if (field == DEVICE_ALERTS) current.copy(devices = enabled) else current.copy(jobs = enabled)
        if (!enabled) {
            val jobs = field == TASK_ALERTS
            rules.reset(jobs)
            val unread = current.events.take(current.unread).count { it.job != jobs }
            state.value = state.value.copy(events = current.events.filter { it.job != jobs }, unread = unread)
            if (unread == 0) context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
        }
    }

    @Synchronized fun seen(context: Context, key: String, clear: Boolean = false) {
        val s = state.value
        if (s.key != key) return
        state.value = s.copy(unread = 0, events = if (clear) emptyList() else s.events)
        context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
    }

    @Synchronized fun receive(context: Context, key: String, peers: List<Peer>, server: JSONObject?) {
        val s = state.value
        if (s.key != key || key.isEmpty() || !s.jobs && !s.devices || !context.prefs().getBoolean("enabled", false)) return
        val devices = mutableSetOf<String>()
        val jobs = mutableSetOf<String>()
        val fresh = mutableListOf<HomeEvent>()
        val now = System.currentTimeMillis()
        fun sample(id: String, name: String, data: JSONObject?) {
            if (!s.devices || data == null || !data.optBoolean("fresh")) return
            val last = data.optJSONObject("latest") ?: return
            if (now / 1000.0 - last.optDouble("observed") !in -10.0..90.0) return
            devices.add(id)
            val fields = listOf("battery", "disk", "cpu_c", "gpu_c", "battery_c").associateWith { last.optDouble(it) }
            val valid = if (last.has("cpu_c_observed") && now / 1000.0 - last.optDouble("cpu_c_observed") !in -10.0..90.0)
                fields - "cpu_c" else fields
            fresh += rules.readings(id, name, valid, last.opt("charging") as? Boolean, now)
        }
        sample("server", "Marvin Server", server)
        peers.filter { it.online && !it.self }.forEach { peer ->
            sample(peer.id, peer.name, peer.metrics)
            val tasks = peer.tasks
            if (s.jobs && tasks?.status == "ready" && tasks.until > SystemClock.elapsedRealtime()) {
                jobs.add(peer.id)
                fresh += rules.tasks(peer.id, peer.name, tasks.rows.map { Completion(it.title, it.state, it.updated) }, now)
            }
        }
        rules.retain(devices, jobs)
        val remaining = s.events.filter { it.source in (if (it.job) jobs else devices) }
        val events = (fresh + remaining).take(30)
        val unread = (fresh.size + s.events.take(s.unread).count { it in remaining }).coerceAtMost(events.size)
        state.value = s.copy(events = events, unread = unread)
        if (fresh.isNotEmpty()) runCatching { announce(context) }
        else if (unread == 0 && s.unread > 0) context.getSystemService(NotificationManager::class.java).cancel(NOTICE)
    }

    @SuppressLint("MissingPermission")
    private fun announce(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        if (!manager.areNotificationsEnabled()) return
        manager.createNotificationChannel(NotificationChannel("devices", "События дома", NotificationManager.IMPORTANCE_DEFAULT))
        val intent = Intent(context, Home::class.java).setAction(OPEN_ALERTS)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val open = PendingIntent.getActivity(context, NOTICE, intent, PendingIntent.FLAG_IMMUTABLE)
        manager.notify(NOTICE, Notification.Builder(context, "devices").setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("События дома").setContentText("Откройте Marvin, чтобы посмотреть изменения")
            .setContentIntent(open).setAutoCancel(true).build())
    }
}
