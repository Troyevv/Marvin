package dev.marvin.app

import androidx.activity.compose.LocalActivity
import android.app.NotificationManager
import android.view.WindowManager
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.json.JSONObject

private val attention = Color(0xffffc87e)
private val positive = Color(0xff92dfba)

private fun stage(job: JSONObject): String = when (job.optString("status")) {
    "queued" -> "В очереди"
    "running" -> "В работе"
    "waiting" -> "Жду решения"
    "done" -> "Готово"
    "cancelled" -> "Остановлено"
    "expired" -> "Время истекло"
    "denied" -> "Отклонено"
    "failed" -> "Не удалось завершить"
    else -> "Уточняю состояние"
}

private fun modelLabel(job: JSONObject, models: List<JSONObject>): String {
    val id = job.optString("model")
    if (id == "auto" || id.isBlank()) return ""
    val model = models.find { it.optString("id") == id || it.optString("name") == id } ?: return ""
    return listOf(model.optString("name"), model.optString("group")).filter { it.isNotBlank() }.joinToString(" · ")
}

@Composable
internal fun ColumnScope.AgentTurns(amber: Boolean, state: AgentState, jobs: List<JSONObject>, back: () -> Unit,
                                    welcome: @Composable () -> Unit, composer: @Composable () -> Unit) {
    val c = MaterialTheme.colorScheme
    val list = rememberLazyListState()
    val current = jobs.lastOrNull()
    val status = current?.optString("status")
    val pending = status == "waiting"
    val working = status == "running" || status == "queued"
    // Only a separately verified request may provide a decision, never a button in the answer.
    val approval = current?.optJSONObject("approval")?.takeIf { pending && state.owner }
    val request = approval?.optString("ticket")
    val countdown = key(request) { approvalCountdown(approval?.optLong("expires") ?: 0L) }
    val approvalVisible by remember(request) {
        derivedStateOf {
            val info = list.layoutInfo
            val item = info.visibleItemsInfo.lastOrNull()
            item != null && item.index == info.totalItemsCount - 1 &&
                item.offset + item.size <= info.viewportEndOffset
        }
    }
    val activity = checkNotNull(LocalActivity.current)
    if (approval != null) {
        DisposableEffect(activity) {
            val window = activity.window
            val flag = WindowManager.LayoutParams.FLAG_SECURE
            val inherited = window.attributes.flags and flag != 0
            if (!inherited) window.addFlags(flag)
            onDispose { if (!inherited) window.clearFlags(flag) }
        }
    }
    val id = current?.getString("id")
    LaunchedEffect(id, status, request) {
        if (current != null) {
            val offset = if (state.truncated) 1 else 0
            // Put the new question at the top. A new decision has priority over older messages.
            list.scrollToItem(offset + jobs.lastIndex + if (pending || working) 1 else 0)
        }
    }
    LazyColumn(Modifier.fillMaxWidth().weight(1f), state = list,
        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 17.dp)) {
        if (state.truncated) item { Text("Показаны последние сообщения", Modifier.padding(bottom = 12.dp),
            color = c.onSurfaceVariant, fontSize = 13.sp) }
        if (jobs.isEmpty() && !state.busy && !state.loading && state.error.isBlank()) item { Column { welcome() } }
        items(jobs, key = { it.getString("id") }) { job ->
            Column(Modifier.fillMaxWidth()) {
                val text = job.optString("question")
                if (text.isNotBlank()) {
                    BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.TopEnd) {
                        Text(text, Modifier.widthIn(max = maxWidth * .9f)
                            .background(if (amber) Color(0xff3a2a1c) else Color(0xff203b57),
                                RoundedCornerShape(21.dp, 21.dp, 5.dp, 21.dp))
                            .padding(horizontal = 16.dp, vertical = 12.dp), fontSize = 15.sp, lineHeight = 23.sp)
                    }
                    Spacer(Modifier.height(18.dp))
                }
                Row(Modifier.fillMaxWidth().padding(bottom = 9.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                    AgentLogo(amber, 22.dp)
                    Text("Марвин", fontFamily = brand, fontSize = 15.sp)
                    Text(modelLabel(job, state.models), Modifier.weight(1f), color = c.onSurfaceVariant,
                        maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 12.sp)
                    Text(agentTime(job.optLong("at")), color = c.onSurfaceVariant, fontSize = 12.sp)
                }
                AgentSteps(job)
                Response(job)
                if (job !== current) Spacer(Modifier.height(23.dp))
            }
        }
        if (pending) item {
            if (approval != null) RequestCard(approval, countdown.value)
            else Text(if (!state.owner) "Подтвердить действие может только владелец."
                else "Проверьте выбор телефона владельца в настройках агента на портале.",
                color = attention)
        }
        if (working) item {
            val phase = current.optString("phase").takeIf { it.any { ch -> ch in 'А'..'я' } }
            Column(Modifier.fillMaxWidth().padding(top = 27.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                AgentWave(amber)
                Text(phase ?: if (status == "queued") "Задача в очереди" else "Готовлю ответ…",
                    Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    fontFamily = brand, fontSize = 17.sp, textAlign = TextAlign.Center)
                Text("Марвин работает на сервере", color = c.onSurfaceVariant, fontSize = 13.sp)
            }
        }
    }
    when {
        pending && approval != null -> DecisionBar(countdown, !state.busy, approvalVisible, back) { approve ->
            AgentChat.decide(activity, current, approve)
        }
        pending || working -> {
            val manager = activity.getSystemService(NotificationManager::class.java)
            val notifications = manager.areNotificationsEnabled() &&
                manager.getNotificationChannel("agent_answers")?.importance != NotificationManager.IMPORTANCE_NONE
            Column(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally) {
                if (!pending) Row(Modifier.padding(bottom = 8.dp), horizontalArrangement = Arrangement.spacedBy(7.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Icon(painterResource(R.drawable.ic_replies), null, Modifier.size(15.dp), tint = c.onSurfaceVariant)
                    Text(if (notifications) "Сообщу, когда будет ответ" else "Ответ появится в истории чатов",
                        color = c.onSurfaceVariant, fontSize = 13.sp)
                }
                FilledTonalButton(onClick = back, modifier = Modifier.fillMaxWidth().heightIn(min = 47.dp)) {
                    Text("Свернуть чат", fontFamily = brand, fontSize = 15.sp, color = c.primary)
                }
                if (current.optBoolean("can_cancel") && !pending) {
                    TextButton(onClick = { AgentChat.cancel(current.getString("id")) }, enabled = !state.busy) {
                        AgentGlyph(AgentMark.STOP, c.onSurfaceVariant, 19.dp)
                        Spacer(Modifier.width(7.dp))
                        Text("Остановить проверку")
                    }
                }
            }
        }
        else -> composer()
    }
}

@Composable
private fun AgentSteps(job: JSONObject) {
    val rows = job.optJSONArray("steps") ?: return
    if (rows.length() == 0) return
    val c = MaterialTheme.colorScheme
    val completed = job.optString("status") == "done"
    var expanded by remember(completed) { mutableStateOf(!completed) }
    val count = (0 until rows.length()).count { rows.getJSONObject(it).optString("state") == "ok" }
    val summary = when {
        !completed || count != rows.length() -> "Ход работы"
        count % 100 in 11..14 -> "Выполнено $count этапов"
        count % 10 == 1 -> "Выполнен $count этап"
        count % 10 in 2..4 -> "Выполнено $count этапа"
        else -> "Выполнено $count этапов"
    }
    val start = agentTime(job.optLong("created"))
    val end = agentTime(job.optLong("at"))
    val phase = if (completed && start.isNotBlank() && end.isNotBlank() && start != end) "$start – $end" else stage(job)
    Row(Modifier.fillMaxWidth().heightIn(min = 46.dp)
        .clickable(role = Role.Button, onClickLabel = if (expanded) "Свернуть этапы" else "Показать этапы") {
            expanded = !expanded
        }, horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        AgentGlyph(if (completed && count == rows.length()) AgentMark.CHECK else AgentMark.STEPS, c.primary, 18.dp)
        Text(summary, Modifier.weight(1f), fontFamily = brand, color = c.primary, fontSize = 14.sp, lineHeight = 19.sp)
        Text(phase, color = c.onSurfaceVariant, fontSize = 13.sp)
        Icon(painterResource(R.drawable.ic_caret_down), null, Modifier.size(17.dp).rotate(if (expanded) 180f else 0f),
            tint = c.primary)
    }
    if (expanded) repeat(rows.length()) { i ->
        val step = rows.getJSONObject(i)
        val state = step.optString("state")
        val ink = when (state) {
            "ok" -> positive
            "running" -> c.primary
            "error" -> c.error
            "partial", "clarify" -> attention
            else -> c.onSurfaceVariant
        }
        val hint = when (state) {
            "ok" -> "Готово"
            "running" -> "В работе"
            "error" -> "Ошибка"
            "partial" -> "Частичный результат"
            "clarify" -> "Нужно уточнение"
            "cancelled" -> "Отменено"
            else -> "Ожидает"
        }
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Column(Modifier.fillMaxHeight().padding(top = 7.dp).semantics { contentDescription = hint },
                horizontalAlignment = Alignment.CenterHorizontally) {
                if (state == "running") Icon(painterResource(R.drawable.ic_pulse), null, Modifier.size(20.dp), tint = ink)
                else AgentGlyph(when (state) {
                    "ok" -> AgentMark.CHECK
                    "error", "cancelled" -> AgentMark.STOP
                    else -> AgentMark.CLOCK
                }, ink)
                if (i < rows.length() - 1) Spacer(Modifier.weight(1f).width(1.dp).background(c.outlineVariant))
            }
            Column(Modifier.weight(1f).padding(vertical = 7.dp)) {
                Text(step.optString("label"), fontFamily = brand, color = if (state == "ok") c.onSurface else ink,
                    fontSize = 14.sp, lineHeight = 21.sp)
                val detail = step.optString("detail")
                if (detail.isNotBlank()) Text(detail, color = c.onSurfaceVariant, fontSize = 13.sp, lineHeight = 19.sp)
            }
            val time = agentTime(step.optLong("at"))
            if (time.isNotEmpty()) Text(time, Modifier.padding(top = 7.dp), color = c.onSurfaceVariant, fontSize = 12.sp)
        }
    }
}

@Composable
private fun Response(job: JSONObject) {
    val c = MaterialTheme.colorScheme
    val status = job.optString("status")
    val answer = job.optString("answer")
    val details = job.optString("error")
    val rich = job.optJSONObject("rich_response")
    val done = status == "done"
    val quiet = status in listOf("running", "waiting", "queued")
    if (quiet && answer.isBlank() && rich == null && details.isBlank()) return
    Column(Modifier.fillMaxWidth().padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (!quiet) {
            val color = if (done) positive else if (status == "failed") c.error else attention
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                AgentGlyph(if (done) AgentMark.CHECK else AgentMark.STOP, color)
                Text(stage(job), fontFamily = brand, color = color, fontSize = 17.sp)
            }
        }
        if (answer.isNotBlank()) BriefText(answer)
        if (details.isNotBlank() && details != answer) Text(details, color = c.error)
        if (rich != null) {
            Column(Modifier.fillMaxWidth().background(c.surfaceContainerHigh, RoundedCornerShape(19.dp))
                .padding(15.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                RichBlocks(rich, answer, "") { AgentChart(it) }
            }
        }
        if (done && job.optLong("at") > 0) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                AgentGlyph(AgentMark.CLOCK, c.onSurfaceVariant, 14.dp)
                Text("Ответ получен в " + agentTime(job.optLong("at")), color = c.onSurfaceVariant, fontSize = 12.sp)
            }
        }
    }
}

@Composable
private fun approvalCountdown(expires: Long): State<Long> {
    fun seconds() = ((expires - System.currentTimeMillis()).coerceAtLeast(0) + 999) / 1000
    return produceState(initialValue = seconds(), key1 = expires) {
        while (value > 0) {
            delay((expires - System.currentTimeMillis()).coerceIn(1L, 1000L))
            value = seconds()
        }
    }
}

@Composable
private fun RequestCard(approval: JSONObject, left: Long) {
    val c = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(20.dp)
    Column(Modifier.padding(top = 12.dp).fillMaxWidth().background(c.surfaceContainerHigh, shape)
        .border(1.dp, attention.copy(.52f), shape).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            AgentGlyph(AgentMark.SHIELD, attention, 17.dp)
            Text("Нужно решение", Modifier.weight(1f), fontFamily = brand, fontSize = 13.sp, color = attention)
            AgentGlyph(AgentMark.CLOCK, attention, 15.dp)
            // Announce the deadline in coarse intervals, not once every second over TalkBack.
            val deadline = when {
                left <= 0 -> "Время истекло"
                left <= 10 -> "Осталось не больше десяти секунд"
                left <= 30 -> "Осталось не больше тридцати секунд"
                else -> "Оставшееся время в минутах — " + (left + 59) / 60
            }
            Text(if (left == 0L) "Истекло" else
                (left / 60).toString().padStart(2, '0') + ":" + (left % 60).toString().padStart(2, '0'),
                Modifier.widthIn(min = 56.dp).clearAndSetSemantics { contentDescription = deadline },
                fontFamily = brand, color = attention, fontSize = 15.sp)
        }
        Text(approval.getString("title"), fontFamily = brand, fontSize = 20.sp, lineHeight = 26.sp)
        val detail = approval.optString("detail")
        if (detail.isNotBlank()) Text(detail, color = c.onSurfaceVariant, fontSize = 14.sp, lineHeight = 21.sp)
        val command = approval.optString("command")
        if (command.isNotBlank()) Text(command, Modifier.fillMaxWidth()
            .background(c.background, RoundedCornerShape(10.dp)).padding(12.dp),
            fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp)
    }
}

@Composable
private fun DecisionBar(countdown: State<Long>, enabled: Boolean, visible: Boolean,
                        back: () -> Unit, decide: (Boolean) -> Unit) {
    val c = MaterialTheme.colorScheme
    val live by remember(countdown) { derivedStateOf { countdown.value > 0L } }
    HorizontalDivider(color = c.outlineVariant)
    Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(9.dp)) {
        if (live) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                AgentGlyph(AgentMark.SHIELD, c.onSurfaceVariant, 14.dp)
                Text(if (visible) "Отпечаток или PIN для подтверждения" else "Прокрутите до конца запроса",
                    color = c.onSurfaceVariant,
                    fontSize = 12.sp, lineHeight = 18.sp)
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                TextButton(onClick = { decide(false) }, enabled = enabled,
                    colors = ButtonDefaults.textButtonColors(contentColor = Color(0xffffb9aa))) {
                    Text("Отклонить")
                }
                Button(onClick = { decide(true) }, enabled = enabled && visible, modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                    contentPadding = PaddingValues(horizontal = 8.dp, vertical = 8.dp)) {
                    AgentGlyph(AgentMark.LOCK, c.onPrimary, 18.dp)
                    Spacer(Modifier.width(6.dp))
                    Text("Разрешить один раз", fontFamily = brand, fontSize = 14.sp,
                        lineHeight = 18.sp, textAlign = TextAlign.Center)
                }
            }
        } else {
            Text("Время подтверждения истекло", color = attention)
            TextButton(onClick = back) { Text("Вернуться в историю") }
        }
    }
}
