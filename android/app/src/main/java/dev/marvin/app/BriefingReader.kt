package dev.marvin.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val sections = mapOf("news" to "Новости", "calendar" to "Календарь", "projects" to "Проекты",
    "tasks" to "Задачи", "system" to "Система", "server" to "Сервер", "steam" to "Steam",
    "recommendations" to "Рекомендации", "edgpt" to "EDGPT")

private fun date(time: Double) = SimpleDateFormat("d MMMM · HH:mm", Locale.forLanguageTag("ru"))
    .format(Date((time * 1000).toLong()))

private fun section(card: JSONObject) = sections[card.optString("category")] ?: "Dot"

@Composable
private fun Story(card: JSONObject, now: Double) {
    val c = MaterialTheme.colorScheme
    val severity = when (card.optString("severity")) {
        "critical" -> "Критично"
        "warning" -> "Внимание"
        else -> null
    }
    val accent = when (card.optString("severity")) {
        "critical" -> c.error
        "warning" -> Color(0xffffc174)
        else -> c.primary
    }
    val state = when {
        card.optString("availability") == "unavailable" -> "Нет данных"
        card.optString("availability") == "last_known" || card.optDouble("expires") <= now -> "Последние данные"
        else -> null
    }
    val shape = RoundedCornerShape(24.dp)
    Column(Modifier.fillMaxWidth().background(Brush.linearGradient(listOf(
        accent.copy(.07f).compositeOver(c.surface), c.surfaceVariant.copy(.45f))), shape)
        .border(1.dp, accent.copy(.19f), shape).padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(section(card), Modifier.background(accent.copy(.12f), RoundedCornerShape(9.dp))
                .padding(horizontal = 10.dp, vertical = 5.dp), color = accent,
                fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            Text(listOfNotNull(severity, state).joinToString(" · "), color = accent, fontSize = 13.sp)
        }
        Heading(card.getString("title"))
        val summary = card.getString("text")
        BriefText(summary)
        card.optJSONObject("rich_response")?.let { RichBlocks(it, summary, card.getString("title")) }
        Rule()
        val observed = card.optDouble("observed").takeIf(Double::isFinite)?.let(::date)
        Text(listOfNotNull(card.getString("provenance"), observed).joinToString(" · "),
            color = c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
internal fun BriefingReader(state: Live, profile: String, wide: Boolean, amber: Boolean, back: () -> Unit) {
    val current = state.briefing
    val report = current.edition?.takeIf { state.online && current.supported && current.profile != null }
    val cards = report?.optJSONArray("cards")
    val c = MaterialTheme.colorScheme
    val now by produceState(System.currentTimeMillis() / 1000.0) {
        while (true) {
            kotlinx.coroutines.delay(30_000)
            value = System.currentTimeMillis() / 1000.0
        }
    }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    var menu by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxSize().padding(horizontal = if (wide) 40.dp else 16.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = back, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp).graphicsLayer { rotationZ = 180f })
                Text("Мой дом")
            }
            Spacer(Modifier.weight(1f))
            if (cards != null && cards.length() > 1) Box {
                TextButton(onClick = { menu = true }) {
                    Text("Разделы")
                    Icon(painterResource(R.drawable.ic_caret_down), null, Modifier.size(18.dp))
                }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, containerColor = c.surfaceVariant) {
                    for (i in 0 until cards.length()) DropdownMenuItem(
                        text = { Text(section(cards.getJSONObject(i))) },
                        onClick = { menu = false; scope.launch { list.scrollToItem(i + 1) } })
                }
            }
        }
        LazyColumn(Modifier.fillMaxSize(), state = list, verticalArrangement = Arrangement.spacedBy(16.dp),
            contentPadding = PaddingValues(bottom = 32.dp)) {
            item {
                Box(Modifier.fillMaxWidth()) {
                    Image(painterResource(R.drawable.dot_horizon), null,
                        Modifier.align(Alignment.CenterEnd).widthIn(max = 400.dp).fillMaxWidth().height(126.dp),
                        contentScale = ContentScale.FillWidth, colorFilter = dotTint(amber))
                    Spacer(Modifier.matchParentSize().background(Brush.verticalGradient(
                        0f to c.background, .23f to Color.Transparent, .76f to Color.Transparent, 1f to c.background))
                        .background(Brush.horizontalGradient(0f to c.background, .5f to c.background.copy(.87f),
                            .74f to Color.Transparent, .93f to Color.Transparent, 1f to c.background)))
                    Column(Modifier.align(Alignment.CenterStart).fillMaxWidth(.7f).padding(vertical = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (current.profile != null) Text(profile, color = c.primary, fontWeight = FontWeight.SemiBold,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Heading("Брифинг Dot", true)
                        if (report != null) Text(date(report.getDouble("generated")) +
                            (if (now >= report.getDouble("valid_until")) " · Архивный выпуск" else ""),
                            color = c.onSurfaceVariant, fontSize = 14.sp)
                    }
                }
            }
            if (cards == null) {
                item {
                    Text(when {
                        !state.online -> "Нет связи с Marvin Server. Брифинг появится после подключения."
                        !current.supported -> "Для чтения брифинга обновите Marvin Server."
                        current.profile == null -> "Брифинг доступен на личных устройствах. Выберите профиль на странице владельца сервера."
                        else -> "В этом профиле пока нет выпуска. Когда ПК передаст брифинг, он появится здесь."
                    }, color = c.onSurfaceVariant)
                }
            } else items(cards.length()) { i -> Story(cards.getJSONObject(i), now) }
        }
    }
}
