package dev.marvin.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private val clock = DateTimeFormatter.ofPattern("HH:mm")
internal fun agentTime(at: Long): String = if (at <= 0) "" else
    Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()).format(clock)

private fun dayLabel(at: Long): String {
    if (at <= 0) return "Ранее"
    val date = Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()).toLocalDate()
    val today = LocalDate.now()
    return when (date) {
        today -> "Сегодня"
        today.minusDays(1) -> "Вчера"
        else -> date.format(DateTimeFormatter.ofPattern(if (date.year == today.year) "d MMMM" else "d MMMM yyyy",
            Locale.forLanguageTag("ru")))
    }
}

@Composable
internal fun AgentEntry(amber: Boolean, state: AgentState, open: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val pending = state.owner && state.decisions.isNotEmpty()
    val label = when {
        pending -> "Нужно решение"
        state.unread.isNotEmpty() -> "Новый ответ"
        else -> ""
    }
    val shape = RoundedCornerShape(24.dp)
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(shape)
        .background(c.surfaceContainerHigh).border(1.dp, c.outlineVariant, shape)
        .clickable(role = Role.Button, onClick = open).padding(horizontal = 14.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        AgentLogo(amber, 26.dp)
        Column(Modifier.weight(1f)) {
            Text("Спросить Марвина", fontFamily = brand, color = c.primary)
            if (label.isNotEmpty()) Text(label, color = if (pending) Color(0xffffc87e) else mint,
                style = MaterialTheme.typography.labelMedium)
        }
        Icon(painterResource(R.drawable.ic_replies), null, Modifier.size(20.dp), tint = c.primary)
    }
}

@Composable
private fun GoBack(label: String, back: () -> Unit) {
    IconButton(onClick = back) {
        Icon(painterResource(R.drawable.ic_caret_right), label, Modifier.size(22.dp).rotate(180f),
            tint = MaterialTheme.colorScheme.primary)
    }
}

@Composable
internal fun AgentScreen(amber: Boolean, state: AgentState, close: () -> Unit) {
    val ready = state.online && state.available && state.scope.isNotEmpty()
    val conversation = ready && state.thread.isNotEmpty()
    val back = { if (conversation) AgentChat.open() else close(); Unit }
    BackHandler(onBack = back)
    val c = MaterialTheme.colorScheme
    Box(Modifier.fillMaxSize().background(c.background), Alignment.TopCenter) {
        Column(Modifier.widthIn(max = 720.dp).fillMaxSize().imePadding()) {
            if (!ready) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    GoBack("На главную", close)
                    Heading("Марвин")
                }
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(22.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    AgentLogo(amber, 42.dp)
                    Heading(if (!state.online) "Нет связи с сервером" else "Чат недоступен")
                    Text(state.error.ifBlank {
                        if (!state.online) "Когда связь восстановится, здесь появятся ваши чаты."
                        else "Проверьте привязку личного телефона и доступность агента на сервере."
                    }, color = c.onSurfaceVariant)
                    OutlinedButton(onClick = { AgentChat.refresh() }, enabled = !state.busy) { Text("Проверить снова") }
                }
                return@Column
            }
            key(state.scope) {
                if (conversation) key(state.thread) { Conversation(amber, state, back) }
                else History(amber, state, close)
            }
        }
    }
}

@Composable
internal fun AgentFeedback(state: AgentState) {
    if (state.busy || state.loading) {
        LinearProgressIndicator(Modifier.fillMaxWidth().height(2.dp))
        Text(if (state.loading) "Открываю…" else "Отправляю…",
            Modifier.padding(horizontal = 20.dp, vertical = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 13.sp)
    }
    if (state.error.isNotBlank()) {
        val c = MaterialTheme.colorScheme
        Row(Modifier.fillMaxWidth().background(c.error.copy(.08f)).padding(horizontal = 16.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text(state.error, Modifier.weight(1f).padding(vertical = 8.dp)
                .semantics { liveRegion = LiveRegionMode.Polite }, color = c.error,
                style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = { AgentChat.refresh() }, enabled = !state.busy) { Text("Обновить") }
        }
    }
}

@Composable
private fun ColumnScope.History(amber: Boolean, state: AgentState, close: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val threads = state.threads.sortedByDescending { it.optLong("at") }
    val current = threads.firstOrNull { it.optString("thread") in state.unread }
    val fresh = current?.optString("thread")
    var dismissed by remember { mutableStateOf<String?>(null) }
    val cannotAct = state.busy || state.loading
    val pending = current?.optString("status") == "waiting"
    if (fresh != null && fresh != dismissed) {
        val shape = RoundedCornerShape(24.dp)
        Row(Modifier.padding(horizontal = 14.dp, vertical = 10.dp).clip(shape)
            .background(c.surfaceContainerHigh).border(1.dp, c.primary.copy(.4f), shape)
            .padding(horizontal = 12.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically) {
            Row(Modifier.weight(1f).clickable(enabled = !cannotAct) { AgentChat.open(fresh) }
                .padding(vertical = 7.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(13.dp)) {
                AgentLogo(amber, 33.dp)
                Column {
                    Text("Marvin", color = c.onSurfaceVariant, fontSize = 13.sp)
                    Text(if (pending) "Нужно решение" else "Марвин ответил", fontFamily = brand)
                }
            }
            IconButton({ dismissed = fresh }, Modifier.semantics { contentDescription = "Скрыть уведомление" }) {
                AgentGlyph(AgentMark.CLOSE, c.onSurfaceVariant)
            }
        }
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically) {
        GoBack("На главную", close)
        Text("Чаты с Марвином", Modifier.weight(1f), fontSize = 24.sp, lineHeight = 31.sp, fontFamily = brand)
        if (threads.isNotEmpty()) NewChat(!cannotAct) { AgentChat.newThread() }
    }
    AgentFeedback(state)
    LazyColumn(Modifier.weight(1f).fillMaxWidth(), contentPadding = PaddingValues(horizontal = 20.dp, vertical = 9.dp)) {
        if (threads.isEmpty() && !cannotAct && state.error.isBlank()) item {
            AgentLogo(amber, 45.dp)
            Spacer(Modifier.height(16.dp))
            Heading("Чем помочь?")
            Text("Создайте чат, чтобы задать Марвину вопрос.", color = c.onSurfaceVariant)
        }
        threads.groupBy { dayLabel(it.optLong("at")) }.forEach { (day, group) ->
            item { Text(day, Modifier.padding(top = 16.dp, bottom = 5.dp), color = c.onSurfaceVariant,
                fontSize = 13.sp, fontWeight = FontWeight.SemiBold) }
            items(group, key = { it.getString("thread") }) { row ->
                val id = row.getString("thread")
                val unread = id in state.unread
                val status = when (row.optString("status")) {
                    "running" -> "Марвин работает…"
                    "queued" -> "В очереди"
                    "waiting" -> "Ждёт решения"
                    "failed" -> "Не удалось завершить"
                    "cancelled" -> "Остановлено"
                    else -> if (unread) "Новый ответ" else "Открыть диалог"
                }
                Row(Modifier.fillMaxWidth().heightIn(min = 76.dp)
                    .clickable(enabled = !cannotAct) { AgentChat.open(id) }.padding(vertical = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(13.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Icon(painterResource(R.drawable.ic_replies), null, Modifier.size(22.dp), tint = c.primary)
                    Column(Modifier.weight(1f)) {
                        Text(row.optString("title").ifBlank { "Чат с Марвином" }, fontFamily = brand, fontSize = 15.sp,
                            maxLines = 2, overflow = TextOverflow.Ellipsis, lineHeight = 21.sp)
                        Text(status, fontSize = 13.sp, color = if (unread) mint else c.onSurfaceVariant)
                    }
                    if (unread) {
                        Spacer(Modifier.size(9.dp).background(c.primary, CircleShape))
                        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.primary)
                    } else Text(agentTime(row.optLong("at")), color = c.onSurfaceVariant, fontSize = 12.sp)
                }
                HorizontalDivider(color = c.outlineVariant)
            }
        }
        if (state.truncated) item { Text("Показаны последние чаты", color = c.onSurfaceVariant) }
        item {
            Row(Modifier.padding(vertical = 14.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                AgentGlyph(AgentMark.LOCK, c.onSurfaceVariant, 16.dp)
                Text("Текст ответа скрыт в уведомлениях.", color = c.onSurfaceVariant, fontSize = 13.sp)
            }
        }
    }
    val active = threads.firstOrNull { it.optString("status") in listOf("waiting", "running", "queued") }
    val target = current ?: active
    FilledTonalButton(onClick = {
        if (target != null) AgentChat.open(target.getString("thread")) else AgentChat.newThread()
    }, enabled = !cannotAct, modifier = Modifier.fillMaxWidth().padding(15.dp).heightIn(min = 48.dp)) {
        Text(when {
            target == null -> "Новый чат"
            target.optString("status") == "waiting" -> "Посмотреть запрос"
            fresh != null -> "Прочитать ответ"
            else -> "Вернуться в чат"
        }, color = c.primary, fontFamily = brand, fontSize = 15.sp)
    }
}

@Composable
private fun NewChat(enabled: Boolean, launch: () -> Unit) {
    IconButton(onClick = launch, enabled = enabled, modifier = Modifier.semantics { contentDescription = "Новый чат" }) {
        AgentGlyph(AgentMark.COMPOSE, MaterialTheme.colorScheme.primary.copy(if (enabled) 1f else .4f), 22.dp)
    }
}

@Composable
private fun ColumnScope.Conversation(amber: Boolean, state: AgentState, back: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val focus = LocalFocusManager.current
    var draft by remember { mutableStateOf("") }
    var sending by remember { mutableStateOf<Pair<String, Set<String>>?>(null) }
    var model by remember { mutableStateOf("auto") }
    var choose by remember { mutableStateOf(false) }
    var confirmNew by remember { mutableStateOf(false) }
    val pick = state.models.find { it.optString("id") == model }
    val modelName = if (model == "auto") "Авто" else pick?.optString("name") ?: "Недоступна"
    val blocked = model != "auto" && (pick == null || pick.optBoolean("blocked"))
    val jobs = state.jobs.filter { it.optString("thread") == state.thread }
    val last = jobs.lastOrNull()
    val active = last?.optString("status") in listOf("queued", "running", "waiting")
    val enabled = !state.busy && !state.loading
    // Keep the local draft until the server returns a new matching turn. A missing
    // receipt alone is never a reason to submit a second copy of the message.
    LaunchedEffect(state.busy, state.error, jobs) {
        val sent = sending ?: return@LaunchedEffect
        if (!state.busy && !state.loading) {
            if (draft.trim() == sent.first && jobs.any {
                it.optString("id") !in sent.second && it.optString("question") == sent.first
            }) draft = ""
            sending = null
        }
    }
    val width = LocalWindowInfo.current.containerSize.width
    val compact = with(LocalDensity.current) { width.toDp() < 365.dp || fontScale > 1.25f }
    Row(Modifier.fillMaxWidth().heightIn(min = 72.dp).padding(horizontal = 6.dp, vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
        GoBack("История чатов", back)
        if (!compact) AgentLogo(amber, 29.dp)
        Column(Modifier.weight(1f).padding(start = 5.dp)) {
            Text("Марвин", fontFamily = brand, fontSize = 17.sp, lineHeight = 23.sp)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Light()
                Text("Beelink", color = c.onSurfaceVariant, fontSize = 12.sp, lineHeight = 18.sp)
            }
        }
        Row(Modifier.widthIn(max = if (compact) 109.dp else 132.dp).heightIn(min = 44.dp).clip(CircleShape)
            .background(c.primary.copy(.12f)).clickable(enabled = enabled, role = Role.Button,
                onClickLabel = "Выбор модели") { focus.clearFocus(); choose = true }
            .padding(horizontal = 11.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
            if (model == "auto") Icon(painterResource(R.drawable.ic_lightning), null, Modifier.size(16.dp), tint = c.primary)
            Column(Modifier.weight(1f, fill = false)) {
                Text(modelName, color = if (blocked) c.error else c.primary, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, fontFamily = brand, fontSize = 14.sp, lineHeight = 19.sp)
                val group = pick?.optString("group").orEmpty()
                if (model != "auto" && group.isNotBlank()) Text(group, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    fontSize = 11.sp, lineHeight = 14.sp, color = c.onSurfaceVariant)
            }
            Icon(painterResource(R.drawable.ic_caret_down), null, Modifier.size(15.dp), tint = c.primary)
        }
        NewChat(enabled) {
            if (active || draft.isNotBlank()) confirmNew = true else AgentChat.newThread()
        }
    }
    HorizontalDivider(color = c.outlineVariant)
    AgentFeedback(state)
    AgentTurns(amber, state, jobs, back, welcome = { Welcome(amber, state.owner) { draft = it } }) {
        AgentComposer(draft, { draft = it }, enabled, blocked) {
            focus.clearFocus()
            sending = draft.trim() to jobs.map { it.getString("id") }.toSet()
            AgentChat.send(draft.trim(), model)
        }
    }
    if (choose) AgentModels(state, model, { choose = false }) { model = it; choose = false }
    if (confirmNew) AlertDialog(onDismissRequest = { confirmNew = false }, title = { Text("Начать новый чат?") },
        text = { Text(if (draft.isNotBlank()) "Неотправленный текст будет удалён." else "Текущее поручение останется в истории чатов.") },
        confirmButton = { TextButton(onClick = { confirmNew = false; AgentChat.newThread() }, enabled = enabled) { Text("Новый чат") } },
        dismissButton = { TextButton(onClick = { confirmNew = false }) { Text("Остаться") } })
}

@Composable
private fun Welcome(amber: Boolean, owner: Boolean, fill: (String) -> Unit) {
    val c = MaterialTheme.colorScheme
    Spacer(Modifier.height(18.dp))
    AgentLogo(amber, 44.dp)
    Spacer(Modifier.height(17.dp))
    Heading("Чем помочь?")
    Text(if (owner) "Спроси о сервере или дай поручение." else "Задай Марвину вопрос.",
        Modifier.padding(top = 6.dp, bottom = 18.dp), color = c.onSurfaceVariant, fontSize = 15.sp)
    val prompts = if (owner) listOf("Проверить n8n" to "Проверь, как работает n8n.",
        "Состояние сервера" to "Покажи состояние сервера.") else listOf(
        "Объяснить тему" to "Объясни простыми словами, ", "Составить план" to "Помоги составить план ")
    prompts.forEachIndexed { index, (title, text) ->
        Row(Modifier.fillMaxWidth().heightIn(min = 58.dp).clickable { fill(text) },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(13.dp)) {
            Icon(painterResource(if (index == 0) R.drawable.ic_pulse else R.drawable.ic_hard_drives), null,
                Modifier.size(21.dp), tint = c.primary)
            Text(title, Modifier.weight(1f), fontFamily = brand, fontSize = 15.sp)
            Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp), tint = c.primary)
        }
        HorizontalDivider(color = c.outlineVariant)
    }
}

@Composable
private fun AgentComposer(text: String, update: (String) -> Unit, enabled: Boolean, blocked: Boolean, send: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val submit = enabled && !blocked && text.isNotBlank() && text.length <= 6000
    var focused by remember { mutableStateOf(false) }
    if (blocked || text.length > 6000) Text(if (blocked) "Выберите доступную модель." else "До 6 000 символов",
        Modifier.padding(horizontal = 20.dp), color = c.error, fontSize = 13.sp)
    Row(Modifier.fillMaxWidth().padding(horizontal = 15.dp, vertical = 12.dp)
        .background(c.surfaceContainerHigh, RoundedCornerShape(28.dp))
        .border(1.dp, if (focused) c.primary else c.outlineVariant, RoundedCornerShape(28.dp))
        .padding(start = 17.dp, top = 5.dp, end = 6.dp, bottom = 5.dp),
        verticalAlignment = Alignment.CenterVertically) {
        BasicTextField(text, { update(it) }, Modifier.weight(1f).onFocusChanged { focused = it.isFocused }
            .semantics { contentDescription = "Сообщение Марвину" }, maxLines = 4,
            readOnly = !enabled,
            textStyle = LocalTextStyle.current.copy(color = c.onSurface, fontSize = 15.sp, lineHeight = 23.sp),
            cursorBrush = SolidColor(c.primary),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { if (submit) send() }),
            decorationBox = { editor ->
                Box { if (text.isEmpty()) Text("Написать Марвину", color = c.onSurfaceVariant, fontSize = 15.sp)
                    editor()
                }
            })
        IconButton(onClick = send, enabled = submit, modifier = Modifier.size(46.dp).background(
            c.primary.copy(if (submit) 1f else .52f), CircleShape)) {
            Icon(painterResource(R.drawable.ic_upload_simple), "Отправить сообщение",
                Modifier.size(22.dp), tint = c.background)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AgentModels(state: AgentState, selected: String, dismiss: () -> Unit, select: (String) -> Unit) {
    val c = MaterialTheme.colorScheme
    ModalBottomSheet(onDismissRequest = dismiss, containerColor = c.surfaceContainer,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        dragHandle = null, shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)) {
        LazyColumn(Modifier.fillMaxWidth().heightIn(max = 640.dp), contentPadding = PaddingValues(20.dp)) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Модель", Modifier.weight(1f), fontFamily = brand, fontSize = 22.sp)
                    IconButton(onClick = dismiss, Modifier.semantics { contentDescription = "Закрыть" }) {
                        AgentGlyph(AgentMark.CLOSE, c.onSurfaceVariant)
                    }
                }
                Text("Для следующих сообщений в этом чате.", Modifier.padding(bottom = 14.dp),
                    fontSize = 14.sp, color = c.onSurfaceVariant)
                AgentModelRow("Авто", true, selected == "auto", !state.busy) { select("auto") }
            }
            state.models.filter { it.optString("id") != "auto" }.groupBy { it.optString("group") }
                .forEach { (group, models) ->
                    if (group.isNotBlank()) item {
                        Text(group, Modifier.padding(top = 17.dp, bottom = 4.dp), color = c.primary, fontSize = 14.sp)
                    }
                    items(models) { choice ->
                        val id = choice.optString("id")
                        AgentModelRow(choice.optString("name"), false, selected == id, !state.busy && !choice.optBoolean("blocked"),
                            blocked = choice.optBoolean("blocked")) { select(id) }
                    }
                }
        }
    }
}

@Composable
private fun AgentModelRow(title: String, auto: Boolean, chosen: Boolean, enabled: Boolean,
                          blocked: Boolean = false, select: () -> Unit) {
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(17.dp)
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(shape)
        .then(if (chosen) Modifier.background(c.primary.copy(.09f)).border(1.dp, c.primary.copy(.5f), shape) else Modifier)
        .clickable(enabled = enabled, role = Role.RadioButton, onClick = select)
        .semantics { selected = chosen }.padding(horizontal = if (chosen) 14.dp else 5.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(11.dp)) {
        Icon(painterResource(if (auto) R.drawable.ic_lightning else R.drawable.ic_cube), null, Modifier.size(22.dp),
            tint = if (chosen) c.primary else c.onSurfaceVariant)
        Column(Modifier.weight(1f)) {
            Text(title, color = if (blocked) c.onSurfaceVariant else c.onSurface, fontSize = 15.sp, fontFamily = brand)
            if (auto || blocked) Text(if (blocked) "Недоступна" else "Марвин подберёт модель под запрос",
                color = c.onSurfaceVariant, fontSize = 13.sp, lineHeight = 19.sp)
        }
        if (chosen) AgentGlyph(AgentMark.CHECK, c.primary)
    }
    if (!chosen) HorizontalDivider(color = c.outlineVariant)
}
