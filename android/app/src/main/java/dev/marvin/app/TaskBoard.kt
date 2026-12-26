package dev.marvin.app

import android.os.SystemClock
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.findViewTreeLifecycleOwner
import kotlinx.coroutines.delay
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

@Volatile internal var taskScreenOpen = false

internal data class PcTasks(val status: String, val until: Long = 0, val rows: List<TaskRow> = emptyList())
internal data class TaskRow(val title: String, val state: String, val time: String, val progress: String,
                            val fraction: Float?, val updated: Double) {
    val active get() = state == "running" || state == "queued"
}

private val titles = mapOf("backup" to "Резервная копия", "verify_storage" to "Проверка хранилищ",
    "system_diagnostics" to "Диагностика Windows", "system_file_analysis" to "Анализ файлов",
    "system_disk_scan" to "Анализ диска", "operation" to "Системная операция", "codex" to "Анализ Codex",
    "edgpt_import" to "Импорт журналов Elite Dangerous", "gaming_import" to "Импорт игрового сохранения")
private val states = mapOf("running" to "В работе", "queued" to "В очереди", "succeeded" to "Готово",
    "failed" to "Ошибка", "cancelled" to "Отменено", "interrupted" to "Прервано")
private val stamp = DateTimeFormatter.ofPattern("d MMM · HH:mm", Locale.forLanguageTag("ru"))

internal fun pcTasks(device: JSONObject, supported: Boolean, watching: Boolean): PcTasks {
    if (!device.optBoolean("online")) return PcTasks("offline")
    if (!supported) return PcTasks("server")
    if (!taskScreenOpen && !watching) return PcTasks("waiting")
    val status = device.optString("task_status", "waiting")
    if (status != "ready") return PcTasks(status)
    val lines = device.optJSONArray("task_lines") ?: return PcTasks("waiting")
    val expiry = SystemClock.elapsedRealtime() + device.optLong("task_ttl_ms").coerceIn(0L, 15000L)
    val rows = (0 until lines.length()).map { i ->
        val item = lines.getJSONObject(i)
        val kind = item.getString("kind")
        val done = item.getLong("done")
        val total = item.optLong("total", 0)
        val unit = when (kind) {
            "system_file_analysis" -> "Проверено записей"
            "edgpt_import" -> "Прочитано файлов"
            else -> "Шаги"
        }
        val progress = when {
            total > 0 -> "$unit · $done из $total"
            done > 0 && kind != "codex" -> "$unit · $done"
            else -> ""
        }
        val at = Instant.ofEpochSecond(item.getDouble("updated").toLong()).atZone(ZoneId.systemDefault())
        TaskRow(titles[kind] ?: "Фоновая задача", item.getString("state"), stamp.format(at), progress,
            if (total > 0 && done <= total) done.toFloat() / total else null, item.getDouble("updated"))
    }
    return PcTasks(status, expiry, rows)
}

@Composable
internal fun TaskBoard(state: Live, selected: String?, select: (String) -> Unit) {
    val lifecycle = LocalView.current.findViewTreeLifecycleOwner()?.lifecycle
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, _ ->
            taskScreenOpen = lifecycle?.currentState?.isAtLeast(Lifecycle.State.STARTED) == true
        }
        lifecycle?.addObserver(observer)
        onDispose {
            lifecycle?.removeObserver(observer)
            taskScreenOpen = false
        }
    }
    val pcs = state.peers.filter { it.tasks != null }
    val pc = pcs.find { it.id == selected } ?: pcs.firstOrNull { it.online } ?: pcs.firstOrNull()
    val c = MaterialTheme.colorScheme
    if (pc == null) {
        Heading("Компьютеры")
        Text(if (state.online) "Чтобы видеть задачи, привяжите телефон и компьютер к одному личному профилю."
            else state.status, Modifier.padding(top = 8.dp), color = c.onSurfaceVariant)
        return
    }
    if (pcs.size > 1) {
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            pcs.forEach { item ->
                FilterChip(pc.id == item.id, { select(item.id) }, label = { Text(item.name) })
            }
        }
        Spacer(Modifier.height(8.dp))
    }
    val tasks = requireNotNull(pc.tasks)
    val expired by produceState(false, tasks.until) {
        value = false
        if (tasks.status == "ready") {
            delay((tasks.until - SystemClock.elapsedRealtime()).coerceAtLeast(0))
            value = true
        }
    }
    val rows = if (expired) emptyList() else tasks.rows
    val active = rows.count { it.active }
    val message = when {
        tasks.status == "offline" -> "Компьютер не в сети. Задачи появятся после подключения."
        tasks.status == "server" -> "Обновите Marvin Server, чтобы видеть задачи."
        tasks.status == "upgrade" -> "Обновите Marvin на компьютере, чтобы видеть задачи."
        tasks.status == "denied" -> "На ПК закрыт доступ «Проверка хранилищ и чтение результата». Проверьте раздел «Доступ» в настройках Marvin."
        expired -> "Нет свежих данных. Ждём связь с компьютером."
        tasks.status != "ready" -> "Получаем задачи…"
        rows.isEmpty() -> "Доступных задач пока нет"
        active == 0 -> "Нет активных задач"
        else -> "Активных задач · $active"
    }
    val shape = RoundedCornerShape(22.dp)
    Column(Modifier.fillMaxWidth().background(Brush.linearGradient(listOf(c.primary.copy(.12f),
        c.surfaceVariant.copy(.45f))), shape).border(1.dp, c.primary.copy(.18f), shape).padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Icon(painterResource(R.drawable.ic_desktop), null, Modifier.size(36.dp), tint = c.primary)
            Column {
                Heading(pc.name)
                Text(message, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            }
        }
        rows.take(active).forEach { Rule(); TaskDetail(it) }
    }
    if (rows.size > active) {
        Spacer(Modifier.height(22.dp))
        Heading("Недавние")
        rows.drop(active).forEach {
            Column(Modifier.padding(vertical = 14.dp)) { TaskDetail(it) }
            Rule()
        }
    }
}

@Composable
private fun TaskDetail(row: TaskRow) {
    val c = MaterialTheme.colorScheme
    val ink = when (row.state) {
        "succeeded" -> Color(0xff9ae5ac)
        "failed", "interrupted" -> c.error
        "running" -> c.primary
        else -> c.onSurfaceVariant
    }
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Text(row.title, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            Spacer(Modifier.size(7.dp).background(ink, CircleShape))
            Text(states[row.state].orEmpty(), Modifier.weight(1f), color = ink, style = MaterialTheme.typography.labelLarge)
            Text(row.time, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
        }
        if (row.active && row.fraction != null)
            LinearProgressIndicator(progress = { row.fraction }, modifier = Modifier.fillMaxWidth(),
                trackColor = c.primary.copy(.14f))
        if (row.progress.isNotEmpty())
            Text(row.progress, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
    }
}
