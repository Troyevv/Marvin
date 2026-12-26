package dev.marvin.app

import android.content.Intent
import androidx.core.net.toUri
import android.os.SystemClock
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
import kotlinx.coroutines.delay

@Composable
private fun remaining(until: Long): String {
    val seconds by produceState(0L, until) {
        do {
            value = (until - SystemClock.elapsedRealtime() + 999).coerceAtLeast(0) / 1000
            delay(1000)
        } while (value > 0)
    }
    return "%d:%02d:%02d".format(seconds / 3600, seconds / 60 % 60, seconds % 60)
}

@Composable
internal fun ActiveControl(key: String, manage: () -> Unit) {
    val s by Controls.state.collectAsState()
    val context = LocalContext.current
    val ring by Finder.current.collectAsState()
    ring?.let { id ->
        Button(onClick = { Finder.stop(context, id) }, modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            Text("Выключить сигнал поиска")
        }
    }
    if (s.key != key || s.actions.isEmpty()) return
    Surface(color = MaterialTheme.colorScheme.primary.copy(.12f)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = manage, modifier = Modifier.weight(1f)) {
                Icon(painterResource(R.drawable.ic_control), null, Modifier.size(19.dp))
                Text("  Сессия · " + remaining(s.until))
            }
            TextButton(onClick = { Controls.session(context, key, emptySet()) }) { Text("Остановить") }
        }
    }
}

@Composable
private fun Choice(label: String, value: Boolean, change: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(value, change, Modifier.semantics { contentDescription = label })
    }
}

@Composable
private fun AllActions(actions: Set<String>, start: () -> Unit) {
    if (actions.isEmpty()) return
    Text("Для всех чатов через Marvin Server на 2 часа. " +
        actions.joinToString(" · ") { controlLabels.getValue(it) },
        style = MaterialTheme.typography.bodySmall)
    if (BRIGHTNESS in actions) Text("Процент яркости отключит автояркость.",
        style = MaterialTheme.typography.bodySmall)
    if (actions.any { it in foregroundTools }) Text("Для запуска из фона откройте Marvin.",
        style = MaterialTheme.typography.bodySmall)
    Button(onClick = start, modifier = Modifier.fillMaxWidth()) { Text("Разрешить всё на 2 часа") }
}

@Composable
internal fun ControlDialogs(key: String, show: Boolean, close: () -> Unit) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    val s by Controls.state.collectAsState()
    val ready = key.isNotEmpty() && key == s.key
    if (!show && s.pending == null) return
    val available = Controls.available(context, key).keys
    val all = sessionActions(available, s.finder)
    val pending = s.pending
    if (ready && pending != null && pending.result.status != APPROVED) {
        var twoHours by remember(pending) { mutableStateOf(false) }
        fun answer(yes: Boolean) = Controls.decide(context, key, pending, yes,
            if (yes && twoHours) setOf(pending.plan.tool) else emptySet())
        val launch = pending.plan.tool == LAUNCH
        AlertDialog(onDismissRequest = { answer(false) }, title = { Heading("Запрос ChatGPT") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(pending.plan.title, color = c.primary, style = MaterialTheme.typography.titleLarge)
                    if (launch) Text(pending.plan.target)
                    if (pending.plan.label.isNotEmpty()) Text("Название · " + pending.plan.label)
                    when (pending.plan.tool) {
                        BRIGHTNESS -> if (pending.plan.target != "auto") Text("Автояркость выключится. Для возврата попросите включить её снова.")
                        FIND -> Text("Звук будильника на 30 секунд без геолокации.")
                        ALARM -> Text("Ближайшее указанное время по часам устройства.")
                        TIMER -> Text("Отсчёт начнётся после передачи в «Часы».")
                    }
                    Text("Осталось " + remaining(pending.until), color = c.onSurfaceVariant)
                    if (!pending.delegated && s.actions.isEmpty()) {
                        Rule()
                        Choice("Только это действие на 2 часа", twoHours) { twoHours = it }
                        if (twoHours) {
                            Text("Все чаты через Marvin Server получат доступ к действию «" +
                                controlLabels.getValue(pending.plan.tool) + "» без подтверждения.")
                            if (pending.plan.tool == BRIGHTNESS) Text("Установка процента отключает автояркость.")
                        }
                    } else if (pending.delegated) Text("Для выполнения нужен разблокированный экран и открытый Marvin.")
                    if (!pending.delegated && !twoHours && pending.plan.tool in all) {
                        Rule()
                        AllActions(all) { Controls.decide(context, key, pending, true, all) }
                    }
                }
            },
            confirmButton = {
                Button(onClick = { answer(true) }) {
                    Text(when {
                        twoHours -> "Начать сессию"
                        pending.delegated -> if (launch) "Открыть" else "Передать в часы"
                        else -> "Разрешить один раз"
                    })
                }
            },
            dismissButton = { TextButton(onClick = { answer(false) }) { Text("Отклонить") } })
        return
    }
    if (!show) return
    var selection by remember(key, s.enabled, s.until) { mutableStateOf(emptySet<String>()) }
    val selected = selection.intersect(available) - if (s.finder) setOf(FIND) else emptySet()
    var settingsMissing by remember { mutableStateOf(false) }
    AlertDialog(onDismissRequest = close, title = { Heading("Управление") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (!ready) Text("Подключите устройство к серверу с личным профилем.")
            else {
                Choice("Команды ChatGPT", s.enabled) { Controls.enable(context, key, it) }
                if (!s.enabled) Text("Разрешите запросы с Marvin Server. Вы сможете подтвердить одно действие или начать сессию.")
                else {
                    if (ScreenLab.ready(context, key)) {
                        OutlinedButton(onClick = { close(); ScreenLab.open(context, key) }) { Text("Открыть стенд") }
                    }
                    Choice("Разрешить поиск", s.finder) { Controls.allowFinder(context, key, it) }
                    Text("Если включить, любой чат через Marvin Server сможет подать сигнал на 30 секунд даже без сессии.",
                        style = MaterialTheme.typography.bodySmall, color = c.onSurfaceVariant)
                    Rule()
                    if (selected.isEmpty() && !s.actions.containsAll(all)) {
                        AllActions(all) {
                            Controls.session(context, key, all)
                            close()
                        }
                        Rule()
                    }
                    Text("При разрыве связи сессия завершится.", style = MaterialTheme.typography.bodySmall)
                    if (s.actions.isEmpty()) {
                        Text("Выбрать отдельно", color = c.primary, style = MaterialTheme.typography.titleMedium)
                        Text("На 2 часа для всех чатов через Marvin Server.", style = MaterialTheme.typography.bodySmall)
                        controlLabels.forEach { (tool, title) ->
                            if (tool in available && !(tool == FIND && s.finder)) {
                                Choice(title, tool in selected) {
                                    selection = if (it) selected + tool else selected - tool
                                }
                                if (tool == BRIGHTNESS && tool in selected)
                                    Text("Заданный процент отключает автояркость. Её можно включить обратно через ChatGPT.")
                            }
                        }
                        Rule()
                        if (BRIGHTNESS !in available) {
                            Text("Для яркости нужен доступ к изменению системных настроек Android.")
                            OutlinedButton(onClick = {
                                settingsMissing = runCatching {
                                    context.startActivity(Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                                        ("package:" + context.packageName).toUri()))
                                }.isFailure
                            }) { Text("Настроить яркость") }
                            if (settingsMissing) Text("В настройках Android найдите «Изменение системных настроек» и выберите Marvin.")
                        }
                        if (LAUNCH !in available) Text("Для запуска включите «Список и версии» в модуле «Приложения».")
                        if (FLASHLIGHT !in available) Text("Фонарик недоступен на устройстве.")
                        if (ALARM !in available || TIMER !in available) Text("Для будильников и таймеров требуется совместимое приложение «Часы».")
                    } else {
                        Text("До конца сессии · " + remaining(s.until), color = c.primary)
                        s.actions.forEach { Text(controlLabels.getValue(it)) }
                    }
                    if (s.finder) Text("Постоянный поиск остаётся доступен после завершения сессии.",
                        style = MaterialTheme.typography.bodySmall)
                    s.recent.firstOrNull()?.let { cmd ->
                        Rule()
                        Text("Последний запрос", color = c.primary)
                        Text(cmd.plan.title)
                        Text(when (cmd.result.status) {
                            "succeeded" -> cmd.result.actual?.let { "Выполнено · $it%" } ?: when (cmd.result.reason) {
                                "automatic" -> "Автояркость включена"
                                "playback_started" -> "Сигнал запущен"
                                else -> "Выполнено"
                            }
                            "submitted" -> if (cmd.plan.tool == LAUNCH) "Запуск передан Android" else "Запрос передан в «Часы»"
                            "expired" -> "Время вышло"
                            "cancelled" -> "Отменено"
                            "denied" -> "Отклонено"
                            "needs_review" -> "Результат нужно проверить"
                            APPROVED -> "Подтверждено, ждём связь"
                            else -> when (cmd.result.reason) {
                                "camera_busy" -> "Камера занята"
                                "alarm_muted" -> "Звук будильника выключен"
                                "write_settings_required" -> "Нет доступа к настройкам яркости"
                                "already_ringing" -> "Сигнал уже звучит"
                                else -> "Android не выполнил действие"
                            }
                        })
                    }
                }
            }
        }
    }, confirmButton = {
        if (ready && s.enabled && s.actions.isNotEmpty()) {
            Button(onClick = { Controls.session(context, key, emptySet()) }) { Text("Завершить сессию") }
        } else if (ready && s.enabled && selected.isNotEmpty()) {
            Button(onClick = {
                Controls.session(context, key, selected)
                close()
            }) { Text("Начать сессию") }
        }
    }, dismissButton = { TextButton(onClick = close) { Text("Готово") } })
}
