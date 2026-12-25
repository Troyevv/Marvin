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
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

private val names = linkedMapOf("battery" to "Заряд", "cpu" to "CPU", "gpu" to "GPU",
    "ram" to "Память", "disk" to "Диск", "battery_c" to "Батарея", "cpu_c" to "Процессор",
    "gpu_c" to "Видеокарта", "rx_bps" to "Загрузка", "tx_bps" to "Отправка",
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
internal fun Measurements(view: JSONObject) {
    val latest = view.optJSONObject("latest") ?: return
    val c = MaterialTheme.colorScheme
    val fresh = view.optBoolean("fresh")
    Rule()
    Text((if (fresh) "Измерено " else "Последние данные ") + stamp(latest.getDouble("observed")),
        color = if (fresh) c.primary else c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
    names.forEach { (key, title) ->
        if (latest.has(key)) Row(Modifier.fillMaxWidth()) {
            Text(title, Modifier.weight(1f))
            if (key == "battery" && latest.optBoolean("charging")) Text("Зарядка · ")
            Text(value(key, latest.getDouble(key)), color = c.primary)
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
    var selected by remember { mutableStateOf(choices.first()) }
    val field = selected.takeIf { it in choices } ?: choices.first()
    val values = points.map { it?.optDouble(field)?.takeIf(Double::isFinite) }
    val maximum = values.filterNotNull().maxOrNull() ?: return
    val ceiling = if (field.endsWith("_bps")) maximum.coerceAtLeast(1.0) else maximum.coerceAtLeast(100.0)
    Rule()
    Text("За 7 дней", style = MaterialTheme.typography.titleMedium)
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        choices.forEach { key ->
            FilterChip(selected = field == key, onClick = { selected = key }, label = { Text(names.getValue(key)) })
        }
    }
    Row(Modifier.fillMaxWidth().height(64.dp), verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(2.dp)) {
        values.forEach { n ->
            Spacer(Modifier.weight(1f).height(if (n == null) 1.dp else (3 + 61 * (n / ceiling).coerceIn(0.0, 1.0)).dp)
                .background(if (n == null) c.outline.copy(.35f) else c.primary, RoundedCornerShape(3.dp)))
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
