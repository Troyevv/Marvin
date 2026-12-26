package dev.marvin.app

import android.content.Intent
import android.provider.Settings
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.graphics.drawable.toBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private fun duration(ms: Long): String {
    val minutes = ms / 60000
    return when {
        minutes == 0L -> "< 1 мин"
        minutes < 60 -> "$minutes мин"
        else -> "${minutes / 60} ч ${minutes % 60} мин"
    }
}

@Composable
private fun AppRow(app: LaunchApp, time: Long?, peak: Long, open: () -> Unit) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    val icon by produceState<androidx.compose.ui.graphics.ImageBitmap?>(null, app.id) {
        value = withContext(Dispatchers.IO) {
            runCatching { context.packageManager.getApplicationIcon(app.id).toBitmap(108, 108).asImageBitmap() }.getOrNull()
        }
    }
    Row(Modifier.fillMaxWidth().clickable(onClick = open).padding(vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
        val image = icon
        if (image != null) Image(image, null, Modifier.size(42.dp))
        else Icon(painterResource(R.drawable.ic_apps), null, Modifier.size(42.dp), tint = c.primary)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(app.title, Modifier.weight(1f), fontWeight = FontWeight.SemiBold, maxLines = 2,
                    overflow = TextOverflow.Ellipsis)
                if (time != null) Text(duration(time), color = c.primary, style = MaterialTheme.typography.labelLarge)
            }
            if (time != null) {
                LinearProgressIndicator(progress = { time.toFloat() / peak }, modifier = Modifier.fillMaxWidth(),
                    color = c.primary, trackColor = c.surfaceVariant, drawStopIndicator = {})
            } else Text(app.id, style = MaterialTheme.typography.bodySmall, color = c.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.onSurfaceVariant)
    }
    Rule()
}

@Composable
private fun AccessSwitch(label: String, checked: Boolean, change: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), fontWeight = FontWeight.Medium)
        Switch(checked, change, Modifier.semantics { contentDescription = label })
    }
}

@Composable
private fun AppAccess(key: String, granted: Boolean, generation: Int) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(22.dp)
    var sharing by remember(key, generation, granted) { mutableStateOf(AppTools.sharing(context, key)) }
    var timing by remember(key, generation, granted) { mutableStateOf(granted && AppTools.withTime(context, key)) }
    var missing by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().background(Brush.linearGradient(listOf(c.primary.copy(.12f),
        c.surfaceVariant.copy(.48f))), shape).border(1.dp, c.primary.copy(.22f), shape).padding(17.dp)) {
        Text("Доступ ChatGPT", style = MaterialTheme.typography.titleMedium, color = c.primary)
        Spacer(Modifier.height(6.dp))
        val hint = if (key.isEmpty()) "Для передачи данных подключитесь к серверу с личным профилем."
            else "Данные доступны по запросу во всех чатах с доступом к вашему Marvin Server."
        Text(hint, color = c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
        if (key.isNotEmpty()) {
            AccessSwitch("Список и версии", sharing) {
                AppTools.configure(context, key, it, false)
                sharing = AppTools.sharing(context, key)
                timing = false
            }
            if (sharing && granted) AccessSwitch("Время по приложениям", timing) {
                AppTools.configure(context, key, true, it)
                timing = AppTools.withTime(context, key)
            }
        }
        if (!granted) {
            Rule()
            Text("Для просмотра времени разрешите Marvin доступ к статистике в Android. Передачу в ChatGPT можно включить отдельно.",
                Modifier.padding(vertical = 9.dp), style = MaterialTheme.typography.bodyMedium)
        }
        TextButton(onClick = {
            missing = runCatching { context.startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)) }.isFailure
        }, contentPadding = PaddingValues(0.dp)) {
            Text(if (granted) "Доступ в Android" else "Настроить статистику")
        }
        if (missing) Text("Откройте настройки Android и найдите «Доступ к статистике использования».", color = c.primary)
    }
}

@Composable
internal fun AppScreen(key: String, generation: Int, wide: Boolean, back: () -> Unit) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    var reload by remember { mutableIntStateOf(0) }
    var week by rememberSaveable { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var selected by remember(generation) { mutableStateOf<LaunchApp?>(null) }
    val granted = remember(generation, reload) { context.usageGranted() }
    var list by remember(generation, reload) { mutableStateOf<List<LaunchApp>?>(null) }
    var failed by remember(generation, reload) { mutableStateOf(false) }
    var window by remember(generation, reload, week) { mutableStateOf<UsageWindow?>(null) }
    var loaded by remember(generation, reload, week) { mutableStateOf(false) }
    LaunchedEffect(generation, reload) {
        list = withContext(Dispatchers.IO) { runCatching { context.launchApps() }.getOrNull() }
        failed = list == null
    }
    LaunchedEffect(list, week, generation, reload) {
        val apps = list ?: return@LaunchedEffect
        if (granted) window = withContext(Dispatchers.IO) { runCatching { context.usageWindow(apps, week) }.getOrNull() }
        loaded = true
    }
    val times = window?.times.orEmpty()
    val peak = remember(times) { times.values.maxOrNull() ?: 1L }
    val visible = remember(list, times, query) {
        list.orEmpty().filter { it.title.contains(query.trim(), true) || it.id.contains(query.trim(), true) }
            .sortedWith(compareByDescending<LaunchApp> { times[it.id] ?: 0L }.thenBy { it.title.lowercase() })
    }
    LazyColumn(Modifier.fillMaxSize().imePadding(),
        contentPadding = PaddingValues(horizontal = if (wide) 40.dp else 19.dp, vertical = 10.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = back, contentPadding = PaddingValues(0.dp)) {
                    Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(19.dp).rotate(180f))
                    Text("К модулям")
                }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = { reload++ }) { Text("Обновить") }
            }
            Heading("Приложения", true)
            Spacer(Modifier.height(14.dp))
            AppAccess(key, granted, generation)
            Spacer(Modifier.height(16.dp))
            if (granted) {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    val colors = FilterChipDefaults.filterChipColors(selectedContainerColor = c.primary.copy(.18f),
                        selectedLabelColor = c.primary)
                    FilterChip(!week, { week = false }, label = { Text("Сегодня") }, colors = colors)
                    FilterChip(week, { week = true }, label = { Text("7 дней") }, colors = colors)
                }
                Text(if (loaded && times.isEmpty()) "Android пока не сообщил время за этот период."
                    else "Примерное время на экране по данным Android.", color = c.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(12.dp))
            }
            OutlinedTextField(query, { query = it.take(128) }, Modifier.fillMaxWidth(), singleLine = true,
                label = { Text("Найти приложение") }, shape = RoundedCornerShape(15.dp),
                trailingIcon = { if (query.isNotEmpty()) TextButton(onClick = { query = "" }) { Text("Сброс") } })
            Spacer(Modifier.height(14.dp))
            when {
                failed -> Text("Не удалось получить список. Нажмите «Обновить».", color = c.error)
                !loaded -> LinearProgressIndicator(Modifier.fillMaxWidth())
                visible.isEmpty() -> Text(if (query.isEmpty()) "Нет доступных приложений" else "Совпадений нет")
                else -> Text("На устройстве · " + visible.size, color = c.primary, style = MaterialTheme.typography.titleSmall)
            }
        }
        items(visible, key = { it.id }) { app ->
            AppRow(app, times[app.id], peak) { selected = app }
        }
    }
    selected?.let { app ->
        val version by produceState<AppVersion?>(null, app) {
            value = withContext(Dispatchers.IO) { runCatching { context.version(app) }.getOrNull() }
        }
        AlertDialog(onDismissRequest = { selected = null }, title = { Text(app.title) }, text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(app.id, color = c.primary)
                Text("Версия · " + (version?.name ?: "нет данных"))
                version?.let { Text("Сборка · " + it.code) }
                if (granted) Text((if (week) "За 7 дней" else "Сегодня") + " · " +
                    (times[app.id]?.let { "≈ " + duration(it) } ?: "нет данных"))
            }
        }, confirmButton = { TextButton(onClick = { selected = null }) { Text("Готово") } })
    }
}
