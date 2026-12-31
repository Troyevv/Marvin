package dev.marvin.app

import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.key.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONObject
import kotlin.math.roundToInt

/** A single measured series can be inspected directly in the conversation. Keep gaps. */
@Composable
internal fun AgentChart(block: JSONObject) {
    val series = block.optJSONArray("series")
    val labels = block.optJSONArray("labels")
    if (block.optString("kind") != "line" || series == null || series.length() != 1 ||
        labels == null || labels.length() < 2) return RichChart(block)
    val line = series.getJSONObject(0)
    val unit = block.optString("unit")
    val values = remember(block) {
        val raw = line.getJSONArray("values")
        List(labels.length()) { raw.optDouble(it).takeIf(Double::isFinite) }
    }
    val valid = values.filterNotNull()
    if (valid.isEmpty() || valid.any { it < 0 }) return RichChart(block)
    val max = if (unit == "%" && valid.max() <= 100) 100.0 else valid.max().coerceAtLeast(1.0)
    val c = MaterialTheme.colorScheme
    val lineColor = c.primary
    val pointColor = Color(0xff92dfba)
    var selected by remember(block) { mutableIntStateOf(values.indexOfLast { it != null }) }
    var table by remember(block) { mutableStateOf(false) }
    val readout = labels.getString(selected) + " · " + display(values[selected], unit)
    val name = line.getString("name")
    val last = values.lastIndex
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(block.getString("title"), Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
        Icon(painterResource(R.drawable.ic_pulse), null, Modifier.size(20.dp), tint = c.primary)
    }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(readout, Modifier.weight(1f), fontSize = 13.sp)
        Text(name, Modifier.widthIn(max = 120.dp), fontSize = 13.sp, color = c.onSurfaceVariant)
    }
    Row(horizontalArrangement = Arrangement.spacedBy(7.dp)) {
        Canvas(Modifier.weight(1f).height(100.dp).padding(vertical = 7.dp, horizontal = 5.dp)
            .pointerInput(block) {
                detectTapGestures { at -> selected = (at.x * last / size.width).roundToInt().coerceIn(0, last) }
            }
            .pointerInput(block) {
                detectHorizontalDragGestures { event, _ ->
                    selected = (event.position.x * last / size.width).roundToInt().coerceIn(0, last)
                }
            }
            .onKeyEvent {
                if (it.type != KeyEventType.KeyDown) false else when (it.key) {
                    Key.DirectionLeft -> { selected = (selected - 1).coerceAtLeast(0); true }
                    Key.DirectionRight -> { selected = (selected + 1).coerceAtMost(last); true }
                    else -> false
                }
            }
            .semantics {
                contentDescription = name
                stateDescription = readout
                progressBarRangeInfo = ProgressBarRangeInfo(selected.toFloat(), 0f..last.toFloat(), last - 1)
                setProgress { selected = it.roundToInt().coerceIn(0, last); true }
            }.focusable()) {
            fun x(i: Int) = size.width * i / last
            for (fraction in 0..2) {
                val y = size.height * fraction / 2
                drawLine(c.outlineVariant, Offset(0f, y), Offset(size.width, y), 1.dp.toPx())
            }
            var previous: Offset? = null
            values.forEachIndexed { i, value ->
                val point = value?.let { Offset(x(i), size.height * (1 - it/max).toFloat()) }
                val from = previous
                if (point != null) {
                    if (from == null) drawCircle(lineColor, 2.dp.toPx(), point)
                    else {
                        drawPath(Path().apply {
                            moveTo(from.x, size.height)
                            lineTo(from.x, from.y)
                            lineTo(point.x, point.y)
                            lineTo(point.x, size.height)
                            close()
                        }, lineColor.copy(.09f))
                        drawLine(lineColor, from, point, 2.4.dp.toPx(), StrokeCap.Round)
                    }
                }
                previous = point
            }
            val cx = x(selected)
            drawLine(pointColor, Offset(cx, 0f), Offset(cx, size.height), 1.2.dp.toPx(),
                pathEffect = PathEffect.dashPathEffect(floatArrayOf(3.dp.toPx(), 3.dp.toPx())))
            values[selected]?.let {
                val at = Offset(cx, size.height * (1 - it/max).toFloat())
                drawCircle(pointColor, 4.5.dp.toPx(), at)
                drawCircle(c.surfaceContainerHigh, 4.5.dp.toPx(), at, style = Stroke(1.5.dp.toPx()))
            }
        }
        Column(Modifier.height(100.dp).widthIn(max = 84.dp), horizontalAlignment = Alignment.End,
            verticalArrangement = Arrangement.SpaceBetween) {
            for (level in 2 downTo 0)
                Text(display(max * level / 2, unit), fontSize = 11.sp, lineHeight = 14.sp,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, color = c.onSurfaceVariant)
        }
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        for (i in listOf(0, last)) Text(labels.getString(i), Modifier.weight(1f, fill = false),
            color = c.onSurfaceVariant, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
    HorizontalDivider(color = c.outlineVariant)
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(role = Role.Button) { table = !table },
        verticalAlignment = Alignment.CenterVertically) {
        Text(if (table) "Скрыть значения" else "Все значения", Modifier.weight(1f), color = c.primary,
            fontFamily = brand, fontSize = 14.sp)
        Icon(painterResource(if (table) R.drawable.ic_caret_down else R.drawable.ic_caret_right),
            null, Modifier.size(17.dp), tint = c.primary)
    }
    if (table) DataTable(listOf("Метка", name), values.mapIndexed { i, value ->
        listOf(labels.getString(i), display(value, unit))
    })
}
