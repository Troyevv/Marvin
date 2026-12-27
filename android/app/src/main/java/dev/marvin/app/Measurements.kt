package dev.marvin.app

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.graphics.Brush
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.runtime.saveable.rememberSaveable
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

private val names = linkedMapOf("battery" to "Заряд", "cpu" to "Процессор", "gpu" to "Графика",
    "ram" to "Память", "disk" to "Диск", "battery_c" to "Нагрев батареи", "cpu_c" to "Нагрев CPU",
    "gpu_c" to "Нагрев GPU", "rx_bps" to "Загрузка", "tx_bps" to "Отправка",
    "disk_read_bps" to "Чтение", "disk_write_bps" to "Запись")

private fun stamp(seconds: Double) = SimpleDateFormat("dd.MM · HH:mm", Locale.getDefault())
    .format(Date((seconds * 1000).toLong()))

private fun value(key: String, n: Double): String = when {
    key.endsWith("_c") -> n.roundToInt().toString() + " °C"
    key.endsWith("_bps") -> if (n >= 1048576) "%.1f МБ/с".format(n / 1048576)
        else "%.1f КБ/с".format(n / 1024)
    else -> n.roundToInt().toString() + "%"
}

@Composable
internal fun Snapshot(view: JSONObject?, title: String = "Состояние", tv: Boolean = false) {
    val c = MaterialTheme.colorScheme
    val latest = view?.optJSONObject("latest")
    if (latest == null) {
        if (tv) Heading(title)
        Text("Пока нет показателей", color = c.onSurfaceVariant)
        return
    }
    val fresh = view.optBoolean("fresh")
    val time = stamp(latest.getDouble("observed"))
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), fontFamily = brand, fontWeight = FontWeight.Bold,
            fontSize = if (tv) 24.sp else 18.sp)
        Text(if (fresh) time else "Архив · $time", color = if (fresh) c.onSurfaceVariant else c.primary,
            style = if (tv) MaterialTheme.typography.bodyLarge else MaterialTheme.typography.bodySmall)
    }
    val keys = names.keys.filter { latest.has(it) }.take(4)
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val columns = if (maxWidth >= 464.dp || tv) 4 else 2
        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            keys.chunked(columns).forEach { group ->
                Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    group.forEach { key ->
                        val n = latest.getDouble(key)
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text(names.getValue(key), color = c.onSurfaceVariant,
                                style = if (tv) MaterialTheme.typography.titleMedium else MaterialTheme.typography.bodyMedium)
                            Text(value(key, n), fontSize = if (tv) 30.sp else 23.sp,
                                lineHeight = if (tv) 38.sp else 30.sp, fontFamily = brand, fontWeight = FontWeight.Bold)
                            if (!key.contains('_')) LinearProgressIndicator(
                                progress = { (n / 100).toFloat().coerceIn(0f, 1f) },
                                modifier = Modifier.fillMaxWidth().height(5.dp),
                                color = if (fresh) c.primary else c.onSurfaceVariant,
                                trackColor = c.primary.copy(.15f), gapSize = 0.dp, drawStopIndicator = {})
                        }
                    }
                    if (group.size < columns) Spacer(Modifier.weight((columns - group.size).toFloat()))
                }
            }
        }
    }
}

@Composable
internal fun Measurements(view: JSONObject?) {
    Rule()
    Snapshot(view)
    val latest = view?.optJSONObject("latest") ?: return
    val c = MaterialTheme.colorScheme
    if (latest.optBoolean("charging")) Text("Идёт зарядка", color = c.primary)
    names.keys.filter { latest.has(it) }.drop(4).chunked(2).forEach { keys ->
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            keys.forEach { key ->
                Column(Modifier.weight(1f)) {
                    Text(names.getValue(key), style = MaterialTheme.typography.bodySmall, color = c.onSurfaceVariant)
                    Text(value(key, latest.getDouble(key)))
                }
            }
        }
    }
    val network = when (latest.optString("network")) {
        "wifi" -> "Wi-Fi"
        "mobile" -> "Мобильная сеть"
        "vpn" -> "VPN"
        "other" -> "Другая сеть"
        "offline" -> "Нет сети"
        else -> null
    }
    if (network != null) Text(network, color = c.onSurfaceVariant)
    val trend = view.optJSONArray("trend") ?: return
    val points = List(trend.length()) { trend.optJSONObject(it) }
    val choices = names.keys.filter { key -> points.any { it?.has(key) == true } }
    if (choices.isEmpty()) return
    var selected by rememberSaveable { mutableStateOf(choices.first()) }
    val field = selected.takeIf { it in choices } ?: choices.first()
    val values = points.map { it?.optDouble(field)?.takeIf(Double::isFinite) }
    val maximum = values.filterNotNull().maxOrNull() ?: return
    val ceiling = if (field.endsWith("_bps")) maximum.coerceAtLeast(1.0) else maximum.coerceAtLeast(100.0)
    Rule()
    Heading("За 7 дней")
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        choices.forEach { key ->
            FilterChip(selected = field == key, onClick = { selected = key }, label = { Text(names.getValue(key)) },
                shape = CircleShape, colors = FilterChipDefaults.filterChipColors(
                    selectedContainerColor = c.primary, selectedLabelColor = c.onPrimary),
                border = BorderStroke(1.dp, c.primary.copy(.24f)))
        }
    }
    if (values.count { it != null } == 1) {
        Text("Первый замер · " + value(field, maximum) + ". График появится, когда будут данные за следующий интервал.",
            style = MaterialTheme.typography.bodyMedium, color = c.onSurfaceVariant)
        return
    }
    Box(Modifier.fillMaxWidth().height(110.dp)) {
        Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.SpaceBetween) {
            repeat(5) { HorizontalDivider(color = c.primary.copy(.1f)) }
        }
        Row(Modifier.fillMaxSize(), verticalAlignment = Alignment.Bottom,
            horizontalArrangement = Arrangement.spacedBy(3.dp)) {
            values.forEach { n ->
                val gradient = Brush.verticalGradient(listOf(c.primary, c.primary.copy(.48f)))
                Spacer(Modifier.weight(1f).height(if (n == null) 0.dp else
                    (3 + 107 * (n / ceiling).coerceIn(0.0, 1.0)).dp)
                    .background(gradient, RoundedCornerShape(topStart = 4.dp, topEnd = 4.dp)))
            }
        }
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text("7 дней назад", style = MaterialTheme.typography.labelSmall)
        Text("Сейчас", style = MaterialTheme.typography.labelSmall)
    }
    val minimum = values.filterNotNull().min()
    val range = if (minimum == maximum) value(field, maximum) else "От " + value(field, minimum) + " до " + value(field, maximum)
    Text(range + " · последний замер каждых 6 ч. Пробелы означают отсутствие данных.",
        style = MaterialTheme.typography.bodySmall, color = c.onSurfaceVariant)
}
