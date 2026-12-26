package dev.marvin.app

import android.app.NotificationManager
import android.content.Intent
import android.provider.Settings
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

@Composable
internal fun AlertPanel(live: Live, generation: Int, close: () -> Unit) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    val s by HomeAlerts.state.collectAsState()
    val key = live.inboxKey
    val ready = live.online && key.isNotEmpty() && s.key == key
    val time = remember { DateTimeFormatter.ofPattern("HH:mm").withZone(ZoneId.systemDefault()) }
    val notifications = remember(generation) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.areNotificationsEnabled() && manager.getNotificationChannel("devices")?.importance != NotificationManager.IMPORTANCE_NONE
    }
    LaunchedEffect(ready, s.unread) {
        if (ready && s.unread > 0) HomeAlerts.seen(context, key)
    }
    AlertDialog(onDismissRequest = close, title = { Heading("События дома") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(9.dp)) {
            if (!ready) {
                Text("Для оповещений нужна связь с сервером и личный профиль на этом устройстве.")
            } else {
                @Composable fun option(field: String, title: String, enabled: Boolean, hint: String) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(title, Modifier.weight(1f), color = c.primary, style = MaterialTheme.typography.titleMedium)
                        Switch(enabled, { HomeAlerts.change(context, key, field, it) },
                            Modifier.semantics { contentDescription = title })
                    }
                    Text(hint, color = c.onSurfaceVariant)
                }
                option(DEVICE_ALERTS, "Устройства", s.devices,
                    "Заряд до 15%, диск от 90%, нагрев батареи от 45 °C, процессора или видеокарты от 90 °C. Ваша и общая техника.")
                option(TASK_ALERTS, "Задачи ПК", s.jobs,
                    "Завершение и сбои на ваших компьютерах. Проверка работает в фоне, пока устройства на связи.")
                if (!notifications && (s.devices || s.jobs)) {
                    Text("Системные уведомления выключены.")
                    TextButton(onClick = {
                        runCatching { context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                            .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)) }
                    }) { Text("Настроить в Android") }
                }
                Rule()
                if (s.events.isEmpty()) Text("Новых событий нет", Modifier.padding(vertical = 10.dp), color = c.onSurfaceVariant)
                s.events.forEach {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Icon(painterResource(if (it.success) R.drawable.ic_check_square else R.drawable.ic_pulse),
                            null, Modifier.size(24.dp), tint = if (it.success) c.primary else c.error)
                        Column(Modifier.weight(1f)) {
                            Text(it.title + " · " + time.format(Instant.ofEpochMilli(it.at)), style = MaterialTheme.typography.labelMedium)
                            Text(it.detail, color = c.onSurface)
                        }
                    }
                    Rule()
                }
            }
        }
    }, confirmButton = { TextButton(onClick = close) { Text("Готово") } },
        dismissButton = {
            if (ready && s.events.isNotEmpty()) TextButton(onClick = { HomeAlerts.seen(context, key, true) }) { Text("Очистить") }
        })
}
