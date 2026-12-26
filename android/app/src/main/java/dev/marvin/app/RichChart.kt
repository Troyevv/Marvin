package dev.marvin.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.json.JSONObject
import kotlin.math.abs

private class Plot(block: JSONObject) {
    val kind = block.getString("kind")
    val title = block.getString("title")
    val unit = block.optString("unit")
    val labels = block.getJSONArray("labels").let { a -> List(a.length()) { a.getString(it) } }
    private val series = block.getJSONArray("series")
    val names = List(series.length()) { series.getJSONObject(it).getString("name") }
    val lines = List(names.size) { j ->
        val values = series.getJSONObject(j).getJSONArray("values")
        List(labels.size) { i -> values.optDouble(i).takeIf(Double::isFinite) }
    }
    private val valid = lines.flatten().filterNotNull()
    val low = minOf(0.0, valid.minOrNull() ?: 0.0)
    val high = maxOf(0.0, valid.maxOrNull() ?: 0.0)
    val empty = valid.isEmpty()
    fun ratio(value: Double) = if (high == low) 0f else ((value - low) / (high - low)).toFloat()
}

@Composable
private fun Legend(color: Color, name: String, value: String? = null) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Spacer(Modifier.size(9.dp).background(color, CircleShape))
        Text(name, Modifier.weight(1f), color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 14.sp)
        if (value != null) Text(value, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
    }
}

@Composable
private fun Ring(plot: Plot, colors: List<Color>) {
    val values = plot.lines.first()
    val total = values.filterNotNull().sum()
    Text(plot.names.first(), color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (total > 0) Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(148.dp).padding(11.dp)) {
            var start = -90f
            values.forEachIndexed { index, value ->
                val angle = ((value ?: 0.0) / total * 360).toFloat()
                if (angle > 0) drawArc(colors[index], start, angle, false, style = Stroke(19.dp.toPx()))
                start += angle
            }
        }
        val sum = values.filterNotNull().sumOf { it.toBigDecimal() }.stripTrailingZeros().toPlainString()
        if (null !in values && sum.length + plot.unit.length < 10) Text(display(sum, plot.unit), Modifier.widthIn(max = 98.dp),
            fontWeight = FontWeight.Bold, fontSize = 16.sp)
    }
    plot.labels.forEachIndexed { i, label -> Legend(colors[i], label, display(values[i], plot.unit)) }
}

@Composable
private fun Bars(plot: Plot, colors: List<Color>) {
    val baseline = plot.ratio(0.0)
    val c = MaterialTheme.colorScheme
    for (i in plot.labels.indices) {
        Text(plot.labels[i], fontWeight = FontWeight.Medium)
        plot.lines.forEachIndexed { j, line ->
            val value = line[i]
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Canvas(Modifier.weight(1f).height(9.dp)) {
                    drawRect(c.primary.copy(.08f))
                    if (value != null) {
                        val end = plot.ratio(value)
                        drawRect(colors[j], Offset(minOf(baseline, end) * size.width, 0f),
                            Size(abs(end - baseline) * size.width, size.height))
                    }
                }
                Text(display(value, plot.unit), Modifier.widthIn(max = 132.dp), fontSize = 14.sp)
            }
        }
    }
}

@Composable
private fun PlotArea(plot: Plot, colors: List<Color>) {
    val c = MaterialTheme.colorScheme
    val bars = plot.kind == "bar"
    val count = plot.labels.size
    val minWidth = if (bars) (count * (plot.names.size * 7 + 7)).dp else 0.dp
    Text(display(plot.high, plot.unit), color = c.onSurfaceVariant, fontSize = 12.sp)
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val width = maxOf(maxWidth, minWidth)
        Column(Modifier.horizontalScroll(rememberScrollState())) {
            Canvas(Modifier.width(width).height(116.dp).padding(5.dp)
                .semantics { contentDescription = plot.title + ". Точные значения в таблице под графиком." }) {
                fun y(value: Double) = size.height * (1f - plot.ratio(value))
                val zero = y(0.0)
                for (i in 0..3) {
                    val y = size.height * i / 3f
                    drawLine(c.onSurface.copy(.1f), Offset(0f, y), Offset(size.width, y), 1.dp.toPx())
                }
                drawLine(c.onSurface.copy(.3f), Offset(0f, zero), Offset(size.width, zero), 1.dp.toPx())
                val step = size.width / count
                val bar = step * .78f / plot.lines.size
                plot.lines.forEachIndexed { j, line ->
                    var prev: Offset? = null
                    line.forEachIndexed { i, v ->
                        if (v == null) {
                            prev = null
                        } else if (bars) {
                            val x = step * (i + .11f) + bar * j
                            drawRect(colors[j], Offset(x, minOf(zero, y(v))), Size(bar * .9f, abs(y(v) - zero)))
                        } else {
                            val x = if (count == 1) size.width / 2 else size.width * i / (count - 1)
                            val point = Offset(x, y(v))
                            prev?.let { drawLine(colors[j], it, point, 2.4.dp.toPx(), StrokeCap.Round) }
                            if (count <= 18 || prev == null || line.getOrNull(i + 1) == null)
                                drawCircle(colors[j], 3.dp.toPx(), point)
                            prev = point
                        }
                    }
                }
            }
            Row(Modifier.width(width), horizontalArrangement = Arrangement.SpaceBetween) {
                Text(plot.labels.first(), Modifier.widthIn(max = width / 2), fontSize = 12.sp)
                if (count > 1) Text(plot.labels.last(), Modifier.widthIn(max = width / 2), fontSize = 12.sp)
            }
        }
    }
    if (plot.low < 0) Text("Минимум шкалы  " + display(plot.low, plot.unit),
        color = c.onSurfaceVariant, fontSize = 12.sp)
}

@Composable
internal fun RichChart(block: JSONObject) {
    val plot = remember(block) { Plot(block) }
    val c = MaterialTheme.colorScheme
    val colors = listOf(c.primary, Color(0xff84d9b6), Color(0xffbea4fa), Color(0xffff928c),
        Color(0xff70cce5), Color(0xffe6da92), Color(0xffe69ec1), Color(0xff91a8fd),
        Color(0xffa4c481), Color(0xffcd9577), Color(0xff8eaaa4), Color(0xffc7c9dd))
    var values by remember(block) { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().background(c.background.copy(.38f), RoundedCornerShape(16.dp))
        .padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(plot.title, fontWeight = FontWeight.SemiBold)
        if (plot.empty) Text("Нет данных", color = c.onSurfaceVariant)
        if (plot.kind == "donut") Ring(plot, colors)
        else {
            plot.names.forEachIndexed { i, name -> Legend(colors[i], name) }
            if (!plot.empty) {
                if (plot.kind == "horizontal") Bars(plot, colors) else PlotArea(plot, colors)
            }
            TextButton(onClick = { values = !values }, contentPadding = PaddingValues(horizontal = 4.dp)) {
                Text(if (values) "Скрыть значения" else "Все значения")
            }
            if (values) DataTable(listOf("Метка") + plot.names, plot.labels.mapIndexed { i, label ->
                listOf(label) + plot.lines.map { line -> display(line[i], plot.unit) }
            })
        }
    }
}
