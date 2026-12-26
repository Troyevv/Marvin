package dev.marvin.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.*
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONArray
import org.json.JSONObject

internal fun display(value: Any?, unit: String = ""): String {
    if (value == null || value == JSONObject.NULL) return "—"
    val plain = if (value is Number) value.toString().removeSuffix(".0") else value.toString()
    return plain + when (unit.trim()) {
        "" -> ""
        "%" -> "%"
        else -> " " + unit.trim()
    }
}

private fun JSONArray.strings() = List(length()) { display(opt(it)) }

@Composable
internal fun DataTable(labels: List<String>, rows: List<List<String>>) {
    val c = MaterialTheme.colorScheme
    val density = LocalDensity.current
    val measurer = rememberTextMeasurer()
    val style = LocalTextStyle.current.copy(fontSize = 15.sp, lineHeight = 20.sp)
    val header = style.copy(fontWeight = FontWeight.Bold)
    val widths = remember(labels, rows, density, measurer, header) {
        labels.indices.map { i ->
            val title = measurer.measure(labels[i], header, softWrap = false).size.width
            val longest = rows.maxOfOrNull { it[i].length } ?: 0
            with(density) {
                val content = maxOf(title.toDp(), (longest.coerceIn(6, 24) * 9).sp.toDp())
                minOf(content, 220.sp.toDp()) + 26.dp
            }
        }
    }
    BoxWithConstraints(Modifier.fillMaxWidth().background(c.background.copy(.42f), RoundedCornerShape(14.dp))) {
        val extra = (maxWidth - widths.fold(0.dp) { sum, w -> sum + w }).coerceAtLeast(0.dp) / labels.size
        Column(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 4.dp)) {
            for (r in -1 until rows.size) {
                Row(Modifier.background(if (r % 2 == 1) c.primary.copy(.04f) else Color.Transparent)) {
                    val line = if (r < 0) labels else rows[r]
                    for (i in line.indices) Text(line[i], Modifier.width(widths[i] + extra)
                        .padding(horizontal = 10.dp, vertical = 7.dp), style = if (r < 0) header else style,
                        color = if (r < 0) c.primary else c.onSurface)
                }
            }
        }
    }
}

@Composable
private fun Metrics(items: JSONArray) {
    val c = MaterialTheme.colorScheme
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val cols = minOf(items.length(), if (maxWidth >= 540.dp) 4 else if (maxWidth >= 260.dp) 2 else 1)
        if (cols == 0) return@BoxWithConstraints
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            for (start in 0 until items.length() step cols) {
                Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (i in start until minOf(start + cols, items.length())) {
                        val item = items.getJSONObject(i)
                        Column(Modifier.weight(1f).fillMaxHeight().background(c.primary.copy(.08f), RoundedCornerShape(14.dp))
                            .padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(item.getString("label"), color = c.onSurfaceVariant, fontSize = 14.sp, lineHeight = 18.sp)
                            val value = display(item.get("value"), item.optString("unit"))
                            Text(value, color = c.primary, fontWeight = FontWeight.Bold,
                                fontSize = if (value.length < 10) 23.sp else 16.sp, lineHeight = 27.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Notice(status: String, text: String, detail: String = "") {
    val c = MaterialTheme.colorScheme
    val color = when (status) {
        "success" -> Color(0xff9ae5ac)
        "error" -> c.error
        "warning" -> Color(0xffffc174)
        "pending", "skipped" -> c.onSurfaceVariant
        else -> c.primary
    }
    val label = when (status) {
        "success" -> "Готово"
        "error" -> "Ошибка"
        "running" -> "В работе"
        "skipped" -> "Пропущено"
        "pending" -> "Ожидает"
        "warning" -> "Внимание"
        else -> null
    }
    Row(Modifier.fillMaxWidth().background(color.copy(.08f), RoundedCornerShape(12.dp)).padding(12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Spacer(Modifier.padding(top = 7.dp).size(8.dp).background(color, CircleShape))
        Column {
            if (label != null) Text(label, color = color, style = MaterialTheme.typography.labelMedium)
            Text(text, fontWeight = FontWeight.Medium)
            if (detail.isNotBlank()) Text(detail, color = c.onSurfaceVariant, fontSize = 15.sp)
        }
    }
}

@Composable
private fun Code(text: String, language: String) {
    val c = MaterialTheme.colorScheme
    SelectionContainer {
        Column(Modifier.fillMaxWidth().background(c.background.copy(.67f), RoundedCornerShape(12.dp)).padding(12.dp)) {
            if (language.isNotBlank()) Text(language, color = c.primary, style = MaterialTheme.typography.labelLarge)
            Text(text, Modifier.horizontalScroll(rememberScrollState()), fontFamily = FontFamily.Monospace,
                fontSize = 15.sp, lineHeight = 21.sp)
        }
    }
}

// Display only. Markdown cannot start intents, load media or interpret HTML.
private val span = Regex("""\*\*([^*\n]+)\*\*|`([^`\n]+)`|\*([^*\n]+)\*""")
private val bullet = Regex("""^\s*[-*+]\s+""")
private val heading = Regex("""^#{1,3}\s+""")

@Composable
internal fun BriefText(text: String) {
    val c = MaterialTheme.colorScheme
    val parts = remember(text) { text.split("```") }
    for ((index, part) in parts.withIndex()) {
        if (part.isBlank()) continue
        if (index % 2 != 0) {
            Code(part.substringAfter('\n').trimEnd(), part.substringBefore('\n', ""))
            continue
        }
        val styled = remember(part, c) {
            buildAnnotatedString {
                part.trim().lines().forEachIndexed { n, line ->
                    if (n > 0) append('\n')
                    val isTitle = heading.containsMatchIn(line)
                    if (isTitle) pushStyle(SpanStyle(color = c.primary, fontWeight = FontWeight.Bold))
                    val raw = line.replaceFirst(heading, "").replaceFirst(bullet, "•  ")
                    var at = 0
                    for (hit in span.findAll(raw)) {
                        append(raw.substring(at, hit.range.first))
                        val g = hit.groupValues
                        when {
                            g[1].isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(g[1]) }
                            g[2].isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace,
                                color = c.primary, background = c.primary.copy(.09f))) { append(g[2]) }
                            else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(g[3]) }
                        }
                        at = hit.range.last + 1
                    }
                    append(raw.substring(at))
                    if (isTitle) pop()
                }
            }
        }
        Text(styled, fontSize = 16.sp, lineHeight = 24.sp)
    }
}

@Composable
internal fun RichBlocks(response: JSONObject, summary: String, title: String) {
    if (response.optInt("version") != 1) return
    val blocks = response.optJSONArray("blocks") ?: return
    val c = MaterialTheme.colorScheme
    for (i in 0 until blocks.length()) {
        val b = blocks.getJSONObject(i)
        val text = b.optString("text")
        val unit = b.optString("unit")
        when (b.optString("type")) {
            "markdown" -> if (text.trim() != summary.trim()) BriefText(text)
            "heading" -> if (text.trim() != title.trim()) Text(text, fontWeight = FontWeight.Bold, color = c.primary,
                fontSize = when (b.optInt("level", 2)) { 1 -> 21.sp; 2 -> 18.sp; else -> 16.sp })
            "metrics" -> Metrics(b.getJSONArray("items"))
            "table" -> {
                val rows = b.getJSONArray("rows")
                DataTable(b.getJSONArray("columns").strings(), List(rows.length()) { rows.getJSONArray(it).strings() })
            }
            "chart" -> RichChart(b)
            "progress" -> Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text(b.getString("label"), Modifier.weight(1f))
                    Text(display(b.get("value"), "%"), color = c.primary, fontWeight = FontWeight.Bold)
                }
                LinearProgressIndicator(progress = { b.getDouble("value").toFloat() / 100f },
                    modifier = Modifier.fillMaxWidth().height(7.dp), trackColor = c.primary.copy(.14f))
            }
            "status" -> Notice(b.getString("tone"), text)
            "steps" -> {
                val steps = b.getJSONArray("items")
                for (j in 0 until steps.length()) {
                    val step = steps.getJSONObject(j)
                    Notice(step.getString("state"), step.getString("label"), step.optString("detail"))
                }
            }
            "comparison" -> Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(b.getString("label"), color = c.onSurfaceVariant, fontSize = 14.sp)
                Text(buildAnnotatedString {
                    append(display(b.get("before"), unit) + "   →   ")
                    withStyle(SpanStyle(color = c.primary, fontWeight = FontWeight.Bold)) {
                        append(display(b.get("after"), unit))
                    }
                }, fontSize = 18.sp)
            }
            "code" -> Code(text, b.optString("language"))
            "divider" -> Rule()
        }
    }
}
