package dev.marvin.app

import android.os.SystemClock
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
    if (s.key != key || s.actions.isEmpty()) return
    val context = LocalContext.current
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
internal fun ControlDialogs(key: String, show: Boolean, close: () -> Unit) {
    val context = LocalContext.current
    val c = MaterialTheme.colorScheme
    val s by Controls.state.collectAsState()
    val ready = key.isNotEmpty() && key == s.key
    val pending = s.pending
    if (ready && pending != null && pending.result.status != APPROVED) {
        var twoHours by remember(pending) { mutableStateOf(false) }
        fun answer(yes: Boolean) = Controls.decide(context, key, pending, yes, twoHours)
        val launch = pending.plan.tool == LAUNCH
        AlertDialog(onDismissRequest = { answer(false) }, title = { Heading("Запрос ChatGPT") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(pending.plan.title, color = c.primary, style = MaterialTheme.typography.titleLarge)
                    if (launch) Text(pending.plan.target)
                    Text("Осталось " + remaining(pending.until), color = c.onSurfaceVariant)
                    if (!pending.delegated && s.actions.isEmpty()) {
                        Rule()
                        Choice("Разрешить на 2 часа", twoHours) { twoHours = it }
                        if (twoHours) Text("Все чаты через Marvin Server смогут " +
                            (if (launch) "открывать доступные приложения." else "менять громкость мультимедиа."))
                    } else if (pending.delegated) Text("Для открытия приложения нужен разблокированный экран и открытый Marvin.")
                }
            },
            confirmButton = {
                Button(onClick = { answer(true) }) {
                    Text(when {
                        twoHours -> "Начать сессию"
                        pending.delegated -> "Открыть"
                        else -> "Разрешить один раз"
                    })
                }
            },
            dismissButton = { TextButton(onClick = { answer(false) }) { Text("Отклонить") } })
        return
    }
    if (!show) return
    val canLaunch = AppTools.sharing(context, key)
    var volume by remember(key, s.enabled, s.until) { mutableStateOf(false) }
    var launch by remember(key, s.enabled, s.until, canLaunch) { mutableStateOf(false) }
    AlertDialog(onDismissRequest = close, title = { Heading("Управление") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (!ready) Text("Подключите устройство к серверу с личным профилем.")
            else {
                Choice("Команды ChatGPT", s.enabled) { Controls.enable(context, key, it) }
                if (!s.enabled) Text("Разрешите запросы с Marvin Server. Вы сможете подтвердить одно действие или начать сессию.")
                else {
                    Rule()
                    if (s.actions.isEmpty()) {
                        Text("Автономно на 2 часа", color = c.primary, style = MaterialTheme.typography.titleMedium)
                        Text("Выбранные действия доступны без подтверждений всем чатам через Marvin Server. При разрыве связи сессия завершится.")
                        Choice("Громкость мультимедиа", volume) { volume = it }
                        if (canLaunch) Choice("Запуск приложений", launch) { launch = it }
                        else Text("Для запуска включите «Список и версии» в модуле «Приложения».", color = c.onSurfaceVariant)
                        if (launch) Text("Из фона Marvin предложит открыть приложение через уведомление.")
                    } else {
                        Text("До конца сессии · " + remaining(s.until), color = c.primary)
                        if (VOLUME in s.actions) Text("Громкость мультимедиа")
                        if (LAUNCH in s.actions) Text("Запуск приложений")
                    }
                    s.recent.firstOrNull()?.let { cmd ->
                        Rule()
                        Text("Последний запрос", color = c.primary)
                        Text(cmd.plan.title)
                        Text(when (cmd.result.status) {
                            "succeeded" -> "Выполнено · ${cmd.result.actual}%"
                            "submitted" -> "Запуск передан Android"
                            "expired" -> "Время вышло"
                            "cancelled" -> "Отменено"
                            "denied" -> "Отклонено"
                            "needs_review" -> "Результат нужно проверить"
                            APPROVED -> "Подтверждено, ждём связь"
                            else -> "Android не выполнил действие"
                        })
                    }
                }
            }
        }
    }, confirmButton = {
        if (ready && s.enabled && s.actions.isNotEmpty()) {
            Button(onClick = { Controls.session(context, key, emptySet()) }) { Text("Завершить сессию") }
        } else if (ready && s.enabled && (volume || launch)) {
            Button(onClick = {
                Controls.session(context, key, buildSet {
                    if (volume) add(VOLUME)
                    if (launch) add(LAUNCH)
                })
                close()
            }) { Text("Начать сессию") }
        }
    }, dismissButton = { TextButton(onClick = close) { Text("Готово") } })
}
