package dev.marvin.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.findViewTreeLifecycleOwner
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private fun received(at: Long) =
    SimpleDateFormat("d MMM · HH:mm", Locale.forLanguageTag("ru")).format(Date(at))

@Composable
internal fun ReplyScreen(connection: Live, inbox: InboxState, amber: Boolean, wide: Boolean) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val c = MaterialTheme.colorScheme
    val ready = connection.online && connection.inboxKey.isNotEmpty() && connection.inboxKey == inbox.scope
    var limit by remember { mutableIntStateOf(30) }
    var selected by remember { mutableStateOf<Letter?>(null) }
    var menu by remember { mutableStateOf(false) }
    var settings by remember { mutableStateOf(false) }
    val rows by produceState<List<Letter>?>(null, ready, inbox.change, limit) {
        value = if (!ready) null else withContext(Dispatchers.IO) { Inbox.list(context, inbox.scope, limit + 1) }
    }
    val letter = selected
    val pad = if (wide) 40.dp else 19.dp
    if (letter != null && ready) {
        BackHandler { selected = null }
        val body by produceState<JSONObject?>(null, inbox.change, letter.id) {
            value = withContext(Dispatchers.IO) { Inbox.read(context, inbox.scope, letter.id) }
            if (value == null) selected = null
        }
        Column(Modifier.fillMaxSize().padding(horizontal = pad)) {
            TextButton(onClick = { selected = null }, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp).graphicsLayer { rotationZ = 180f })
                Text("Все ответы")
            }
            body?.let { message ->
                Column(Modifier.verticalScroll(rememberScrollState()).padding(vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    Text(letter.source + "  ·  " + received(letter.at), color = c.primary)
                    Heading(letter.title, true)
                    Rule()
                    val markdown = message.optString("content_markdown")
                    if (markdown.isNotBlank()) BriefText(markdown)
                    message.optJSONObject("rich_response")?.let { RichBlocks(it, markdown, letter.title) }
                    val status = when (streamState(message, System.currentTimeMillis())) {
                        "open" -> "Ответ дополняется…"
                        "timeout" -> "Обновление ответа прервалось"
                        "cancelled" -> "Отправитель остановил ответ"
                        "error" -> "Не удалось завершить ответ"
                        else -> ""
                    }
                    if (status.isNotEmpty()) Text(status, color = c.primary)
                    message.optString("detail").takeIf { it.isNotBlank() }?.let { Text(it) }
                    Spacer(Modifier.height(18.dp))
                }
                val view = LocalView.current
                val focused = LocalWindowInfo.current.isWindowFocused
                LaunchedEffect(message, focused) {
                    if (!focused) return@LaunchedEffect
                    val lifecycle = view.findViewTreeLifecycleOwner()?.lifecycle ?: return@LaunchedEffect
                    withFrameNanos { }
                    if (!lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED) || !view.hasWindowFocus())
                        return@LaunchedEffect
                    withContext(Dispatchers.IO) { Inbox.displayed(context, inbox.scope, letter.id, message) }
                }
            }
        }
        return
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(horizontal = pad, vertical = 18.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Brand(amber)
                Spacer(Modifier.weight(1f))
                if (ready) IconButton(onClick = { settings = true }) {
                    Icon(painterResource(R.drawable.ic_gear_six), "Настройки ответов", tint = c.primary)
                }
            }
            Spacer(Modifier.height(14.dp))
            Heading("Ответы", true)
            Spacer(Modifier.height(15.dp))
            if (!ready || !inbox.enabled || rows.isNullOrEmpty()) {
                val shape = RoundedCornerShape(22.dp)
                Column(Modifier.fillMaxWidth().background(Brush.linearGradient(listOf(c.primary.copy(.12f),
                    c.surfaceVariant.copy(.43f))), shape).border(1.dp, c.primary.copy(.2f), shape).padding(20.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Icon(painterResource(R.drawable.ic_replies), null, Modifier.size(37.dp), tint = c.primary)
                    Heading(when {
                        !connection.online -> "Нет связи с сервером"
                        !connection.inboxSupported -> "Приём недоступен"
                        !ready -> "Нужен личный профиль"
                        !inbox.enabled -> "Ответы на этом устройстве"
                        rows == null -> "Открываем историю…"
                        else -> "Пока нет ответов"
                    })
                    Text(when {
                        !connection.online -> "При подключении Marvin проверит профиль и откроет историю."
                        !connection.inboxSupported -> "Проверьте обновления Marvin Server и доступное место."
                        !ready -> "Привяжите устройство к своему профилю на сервере."
                        !inbox.enabled -> "Разрешите ChatGPT отправлять ответы через Marvin Server и проверять, открыты ли они. На экране блокировки текст скрыт."
                        else -> "Попросите ChatGPT отправить сюда результат через Marvin Server. Например, отчёт о работе компьютера."
                    }, color = c.onSurfaceVariant)
                    if (ready && !inbox.enabled) Button(onClick = {
                        scope.launch(Dispatchers.IO) { Inbox.configure(context, inbox.scope, enabled = true) }
                    }) { Text("Включить приём") }
                }
            }
            if (ready && !rows.isNullOrEmpty()) {
                Text(if (inbox.unread > 0) "Непрочитанных · ${inbox.unread}" else "Все прочитаны",
                    color = c.primary, modifier = Modifier.padding(vertical = 10.dp))
                Rule()
            }
        }
        if (ready) items(rows.orEmpty().take(limit), key = { it.id }) { row ->
            Column(Modifier.fillMaxWidth().clickable { selected = row }.padding(vertical = 17.dp),
                verticalArrangement = Arrangement.spacedBy(7.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!row.read) Spacer(Modifier.size(8.dp).background(c.primary, CircleShape))
                    Text(row.source, Modifier.weight(1f), color = c.primary, style = MaterialTheme.typography.labelLarge)
                    Text(received(row.at), color = c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                }
                Text(row.title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            }
            Rule()
        }
        if (ready && rows.orEmpty().size > limit) item {
            TextButton(onClick = { limit += 30 }) { Text("Показать ещё") }
        }
    }
    if (settings && ready) AlertDialog(onDismissRequest = { settings = false },
        title = { Text("Настройки ответов") }, text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Принимать ответы", Modifier.weight(1f))
                    Switch(inbox.enabled, { enabled ->
                        scope.launch(Dispatchers.IO) { Inbox.configure(context, inbox.scope, enabled = enabled) }
                    })
                }
                if (!context.getSystemService(android.app.NotificationManager::class.java).areNotificationsEnabled()) {
                    Text("Чтобы получать уведомления «Новый ответ», разрешите их для Marvin в настройках Android.")
                }
                Text("Хранить на этом устройстве")
                Box {
                    OutlinedButton(onClick = { menu = true }) { Text("${inbox.days} дней") }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        periods.forEach { days ->
                            DropdownMenuItem(text = { Text("$days дней") }, onClick = {
                                menu = false
                                scope.launch(Dispatchers.IO) { Inbox.configure(context, inbox.scope, days = days) }
                            })
                        }
                    }
                }
                Text("При сокращении срока старые ответы удалятся сразу. Смена профиля или отвязка удалит всю историю на этом устройстве.")
            }
        }, confirmButton = { TextButton(onClick = { settings = false }) { Text("Готово") } })
}
