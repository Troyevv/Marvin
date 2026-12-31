package dev.marvin.app

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.*

// Keep these marks at the same stroke weight as the surrounding outline icons.
internal enum class AgentMark { CHECK, STOP, CLOCK, LOCK, SHIELD, COMPOSE, CLOSE, STEPS }

@Composable
internal fun AgentGlyph(mark: AgentMark, ink: Color, size: Dp = 20.dp) {
    Canvas(Modifier.size(size)) {
        val u = this.size.width / 24f
        val pen = Stroke(width = 1.6f * u, cap = StrokeCap.Round, join = StrokeJoin.Round)
        fun p(x: Int, y: Int) = Offset(x * u, y * u)
        fun line(x: Int, y: Int, x1: Int, y1: Int) =
            drawLine(ink, p(x, y), p(x1, y1), pen.width, StrokeCap.Round)
        fun check(x: Int, y: Int, small: Boolean = false) {
            val r = if (small) 1 else 3
            line(x-r, y-r, x, y)
            line(x, y, x+2*r, y-2*r)
        }
        fun frame(w: Float, h: Float, x: Int, y: Int) =
            drawRoundRect(ink, p(x, y), Size(w * u, h * u), CornerRadius(1.5f * u), style = pen)
        when (mark) {
            AgentMark.SHIELD -> {
                drawPath(Path().apply {
                    moveTo(3*u, 3*u)
                    lineTo(21*u, 3*u)
                    lineTo(21*u, 10*u)
                    cubicTo(21*u, 16*u, 16*u, 20*u, 12*u, 22*u)
                    cubicTo(8*u, 20*u, 3*u, 16*u, 3*u, 10*u)
                    close()
                }, ink, style = pen)
                check(11, 15)
            }
            AgentMark.LOCK -> {
                frame(16f, 11f, 4, 10)
                drawArc(ink, 180f, 180f, false, p(8, 2), Size(8*u, 8*u), style = pen)
                line(8, 6, 8, 10)
                line(16, 6, 16, 10)
            }
            AgentMark.COMPOSE -> {
                drawPath(Path().apply {
                    moveTo(12*u, 3*u)
                    lineTo(3*u, 3*u)
                    lineTo(3*u, 21*u)
                    lineTo(21*u, 21*u)
                    lineTo(21*u, 13*u)
                    moveTo(18*u, 2*u)
                    lineTo(22*u, 6*u)
                    lineTo(13*u, 15*u)
                    lineTo(9*u, 15*u)
                    lineTo(9*u, 11*u)
                    close()
                }, ink, style = pen)
                line(16, 4, 20, 8)
            }
            AgentMark.CLOSE -> {
                line(5, 5, 19, 19)
                line(5, 19, 19, 5)
            }
            AgentMark.STEPS -> for (y in 5..19 step 7) {
                check(4, y + 1, true)
                line(10, y, 21, y)
            }
            else -> {
                drawCircle(ink, 9.5f * u, style = pen)
                if (mark == AgentMark.CLOCK) {
                    line(12, 6, 12, 12)
                    line(12, 12, 17, 12)
                } else if (mark == AgentMark.STOP) frame(8f, 8f, 8, 8)
                else check(11, 15)
            }
        }
    }
}

@Composable
internal fun AgentLogo(amber: Boolean, size: Dp) {
    Image(painterResource(if (amber) R.drawable.covas else R.drawable.marvin), null, Modifier.size(size))
}

/** Only the visible, active turn animates. The draw layer reads the system-scaled clock. */
@Composable
internal fun AgentWave(amber: Boolean) {
    val accent = MaterialTheme.colorScheme.primary
    val bright = if (amber) accent else Color(0xff71bdff)
    var visible by remember { mutableStateOf(false) }
    val seconds = if (visible && LocalWindowInfo.current.isWindowFocused) {
        rememberInfiniteTransition(label = "Марвин работает").animateFloat(
            initialValue = 0f, targetValue = 50f,
            animationSpec = infiniteRepeatable(tween(50_000, easing = LinearEasing)), label = "Волна")
    } else null
    Box(Modifier.fillMaxWidth().height(112.dp)
        .onGloballyPositioned { visible = !it.boundsInWindow().isEmpty }, Alignment.Center) {
        Spacer(Modifier.matchParentSize().graphicsLayer().drawWithCache {
            val u = 1.dp.toPx()
            val light = Brush.radialGradient(listOf(bright.copy(.25f), bright.copy(0f)),
                center = size.center, radius = size.height * .54f)
            val bars = ((size.width / u / 2 - 32) / 5).toInt().coerceAtLeast(0)
            val falloff = FloatArray(bars) { (1f - it.toFloat() / bars).pow(.62f) }
            val pen = Stroke(width = u)
            onDrawBehind {
                val t = seconds?.value ?: 1.25f
                drawRect(light, alpha = .8f + .18f * sin(t * 2.8f))
                for (side in -1..1 step 2) {
                    for (i in 0 until bars) {
                        val p = i.toFloat() / bars
                        val x = center.x + side * (32 + 5*i) * u
                        val wave = sin(3.75f*t - 6*p + side*.38f)
                        val amplitude = .24f + .76f * wave * wave
                        val h = (1 + (9 + 15 * (.5f + .5f*cos(14*p - 2*t))) * amplitude * falloff[i]) * u
                        drawLine(if (i % 3 == 0) accent else bright,
                            Offset(x, center.y-h), Offset(x, center.y+h), 1.9f*u, StrokeCap.Round,
                            alpha = .15f + .77f * (1-p) * (.5f + .5f*amplitude))
                    }
                }
                repeat(2) { i ->
                    val phase = (t * .54f + i / 2f) % 1
                    drawCircle(accent, (25 + phase * 16) * u, alpha = .42f * (1-phase), style = pen)
                }
            }
        })
        AgentLogo(amber, 40.dp)
    }
}
