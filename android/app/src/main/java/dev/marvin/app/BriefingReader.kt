package dev.marvin.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val sections = mapOf("news" to "Новости", "calendar" to "Календарь", "projects" to "Проекты",
    "tasks" to "Задачи", "system" to "Система", "server" to "Сервер", "steam" to "Steam",
    "recommendations" to "Рекомендации", "edgpt" to "EDGPT")

private fun date(time: Double) = SimpleDateFormat("d MMMM · HH:mm", Locale.forLanguageTag("ru"))
    .format(Date((time * 1000).toLong()))

private fun JSONArray.cells() = (0 until length()).joinToString("  ·  ") {
    if (isNull(it)) "—" else get(it).toString()
}

// These are display values only. Never execute markup, open URLs or load remote media.
private fun details(block: JSONObject): String {
    val items = block.optJSONArray("items") ?: JSONArray()
    return when (block.optString("type")) {
        "metrics", "steps" -> (0 until items.length()).joinToString("\n") { i ->
            val item = items.getJSONObject(i)
            val detail = item.optString("detail")
            if (item.has("value")) item.getString("label") + "   " + item.get("value") + item.optString("unit")
            else listOf(item.getString("label"), detail).filter(String::isNotBlank).joinToString(" · ")
        }
        "table" -> {
            val rows = block.getJSONArray("rows")
            block.getJSONArray("columns").cells() + "\n" +
                (0 until rows.length()).joinToString("\n") { rows.getJSONArray(it).cells() }
        }
        "chart" -> {
            val labels = block.getJSONArray("labels")
            val series = block.getJSONArray("series")
            block.getString("title") + "\n" + (0 until labels.length()).joinToString("\n") { i ->
                labels.getString(i) + " · " + (0 until series.length()).joinToString(" / ") { j ->
                    val line = series.getJSONObject(j)
                    val points = line.getJSONArray("values")
                    line.getString("name") + " " + if (points.isNull(i)) "—" else points.get(i).toString() + block.optString("unit")
                }
            }
        }
        "comparison" -> block.getString("label") + " · " + block.get("before") + " → " +
            block.get("after") + block.optString("unit")
        "progress" -> block.getString("label") + " · " + block.get("value") + "%"
        else -> block.optString("text")
    }
}

@Composable
private fun Story(card: JSONObject, now: Double) {
    val c = MaterialTheme.colorScheme
    val accent = if (card.optString("severity") == "critical") c.error else c.primary
    val expired = card.optDouble("expires") <= now
    val category = sections[card.optString("category")] ?: "Dot"
    val state = when {
        card.optString("availability") == "unavailable" -> "Нет данных"
        card.optString("availability") == "last_known" || expired -> "Последние данные"
        else -> null
    }
    Surface(shape = RoundedCornerShape(20.dp), color = c.surface, border = BorderStroke(1.dp, accent.copy(.2f))) {
        Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(listOfNotNull(category, state).joinToString("  ·  "), color = accent, fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold)
            Heading(card.getString("title"))
            Text(card.getString("text"), fontSize = 16.sp, lineHeight = 24.sp)
            val blocks = card.optJSONObject("rich_response")?.optJSONArray("blocks")
            if (blocks != null) {
                for (i in 0 until blocks.length()) {
                    val block = blocks.getJSONObject(i)
                    val text = details(block)
                    if (block.optString("type") == "divider") Rule()
                    else if (text.isNotBlank() && text != card.getString("text"))
                        Text(text, fontSize = 15.sp, lineHeight = 22.sp,
                            color = if (block.optString("type") == "heading") accent else c.onSurface)
                }
            }
            Rule()
            val observed = card.optDouble("observed").takeIf(Double::isFinite)?.let(::date)
            Text(listOfNotNull(card.getString("provenance"), observed).joinToString(" · "),
                color = c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
internal fun BriefingReader(state: Live, profile: String, wide: Boolean, back: () -> Unit) {
    val current = state.briefing
    val report = current.edition
    val c = MaterialTheme.colorScheme
    val now = System.currentTimeMillis() / 1000.0
    Column(Modifier.fillMaxSize().padding(horizontal = if (wide) 40.dp else 18.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = back, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(18.dp).graphicsLayer { rotationZ = 180f })
                Text("Мой дом")
            }
            Spacer(Modifier.weight(1f))
            if (current.profile != null) Text(profile, color = c.onSurfaceVariant, maxLines = 1)
        }
        LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(14.dp),
            contentPadding = PaddingValues(top = 8.dp, bottom = 32.dp)) {
            item { Heading("Брифинг Dot", true) }
            if (!state.online || !current.supported || current.profile == null || report == null) {
                item {
                    Text(when {
                        !state.online -> "Нет связи с Marvin Server. Брифинг появится после подключения."
                        !current.supported -> "Для чтения брифинга обновите Marvin Server."
                        current.profile == null -> "Брифинг доступен на личных устройствах. Выберите профиль на странице владельца сервера."
                        else -> "В этом профиле пока нет выпуска. Когда ПК передаст брифинг, он появится здесь."
                    }, color = c.onSurfaceVariant)
                }
            } else {
                item {
                    Text(date(report.getDouble("generated")) +
                        (if (now >= report.getDouble("valid_until")) " · Архивный выпуск" else ""), color = c.primary)
                }
                val cards = report.getJSONArray("cards")
                items(cards.length()) { i -> Story(cards.getJSONObject(i), now) }
            }
        }
    }
}
