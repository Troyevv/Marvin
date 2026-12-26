package dev.marvin.app

import androidx.compose.animation.core.*
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Spacer
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalWindowInfo
import kotlin.math.*

/** Only the character's drawing layer reads the clock. Clipped headers and covered windows stop it.
 * Compose's animation clock honours the system duration scale, including reduced motion. */
@Composable
internal fun DotHorizon(amber: Boolean, modifier: Modifier, pressed: Boolean = false, gaze: Float = 0f) {
    var visible by remember { mutableStateOf(false) }
    val look = animateFloatAsState(gaze, tween(360), label = "Look toward selection")
    val touch = animateFloatAsState(if (pressed) 1f else 0f, tween(100), label = "Greeting")
    val cycle = if (visible && LocalWindowInfo.current.isWindowFocused) {
        rememberInfiniteTransition(label = "Dot").animateFloat(0f, 1f,
            infiniteRepeatable(tween(14400, easing = LinearEasing)), label = "Orbit")
    } else null
    val light = if (amber) Color(0xffffd09a) else Color(0xffa4dbff)
    val shine = if (amber) Color(0xfffff1cb) else Color(0xffe6faff)
    val violet = if (amber) Color(0xffed865d) else Color(0xff958bff)
    val shade = if (amber) Color(0xff713b36) else Color(0xff344686)
    val face = if (amber) Color(0xff321d20) else Color(0xff101b39)
    Box(modifier.clipToBounds().onGloballyPositioned { visible = !it.boundsInWindow().isEmpty }) {
        Spacer(Modifier.matchParentSize().graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
        .drawWithCache {
            val w = size.width
            val h = size.height
            val r = min(w * .087f, h * .19f)
            val anchor = Offset(w - r * 2.45f, h * .55f)
            val sky = Brush.radialGradient(listOf(violet.copy(.22f), violet.copy(0f)), anchor, r * 3f)
            val ribbons = List(25) { i ->
                val t = i / 24f
                Path().apply {
                    moveTo(0f, h * (.79f + t * .1f))
                    cubicTo(w * .32f, h * (.56f + t * .34f), w * .46f, h * (1.08f - t * .48f),
                        w * .68f, h * (.76f + t * .08f))
                    cubicTo(w * .8f, h * (.59f + t * .21f), w * .9f, h * (.77f - t * .32f),
                        w, h * (.48f + t * .31f))
                }
            }
            val silk = Brush.horizontalGradient(0f to light.copy(0f), .37f to violet.copy(.13f),
                .62f to light.copy(.38f), .79f to shine.copy(.72f), 1f to light.copy(.18f))
            val rays = List(56) { i ->
                Offset(w * (.37f + .62f * ((i * 43) % 59) / 59f), h * (.15f + .6f * ((i * 17) % 61) / 61f))
            }
            onDrawBehind {
                drawRect(sky)
                rays.forEachIndexed { i, point ->
                    drawCircle(light.copy(if (i % 5 == 0) .5f else .23f), r * .014f, point)
                }
                ribbons.forEachIndexed { i, line ->
                    drawPath(line, silk, alpha = if (i % 12 == 0) .94f else .34f,
                        style = Stroke(if (i % 12 == 0) r * .021f else r * .012f))
                }
            }
        })
        // Keep the star field and paths outside the animated layer, including on 4K televisions.
        Spacer(Modifier.matchParentSize().graphicsLayer().drawWithCache {
            val r = min(size.width * .087f, size.height * .19f)
            val anchor = Offset(size.width - r * 2.45f, size.height * .55f)
            val ball = Brush.radialGradient(0f to shine, .31f to light,
                .77f to shade, 1f to violet, center = Offset(-.57f * r, -.69f * r), radius = r * 1.94f)
            val aura = Brush.radialGradient(listOf(light.copy(.44f), light.copy(0f)), Offset.Zero, r * 1.64f)
            val orbit = Rect(-1.62f * r, -.58f * r, 1.62f * r, .58f * r)
            val stroke = Stroke(width = (.032f * r).coerceAtLeast(1f))
            onDrawBehind {
                val time = cycle?.value ?: 0f
                val phase = time * 2f * PI.toFloat()
                val lift = sin(phase * 3f)
                val blink = (abs((time * 4f) % 1f - .69f) * 34f).coerceIn(.09f, 1f)
                val response = touch.value
                translate(anchor.x + r * .046f * sin(phase * 2f), anchor.y + r * (.115f * lift + .1f * response)) {
                    scale(1f + response * .08f, pivot = Offset.Zero) {
                        drawCircle(aura, r * 1.65f, Offset.Zero)
                        rotate(-19f + 4f * sin(phase), Offset.Zero) {
                            drawArc(light.copy(.7f), 180f, 180f, false, orbit.topLeft, orbit.size, style = stroke)
                            fun moon() {
                                val position = Offset(orbit.right * cos(phase - 1f), orbit.bottom * sin(phase - 1f))
                                drawCircle(light.copy(.18f), r * .22f, position)
                                drawCircle(shine, r * .102f, position)
                            }
                            if (sin(phase - 1f) < 0f) moon()
                            drawCircle(ball, r, Offset.Zero)
                            drawCircle(shine.copy(.49f), r, Offset.Zero, style = stroke)
                            rotate(9f + 2f * lift, Offset.Zero) {
                                val x = r * (-.14f + look.value * .19f + .055f * sin(phase))
                                val y = -.07f * r + .042f * r * lift
                                val eye = Size(r * .225f, r * .33f * blink)
                                for (side in -1..1 step 2) {
                                    val center = Offset(x + side * .29f * r, y)
                                    drawOval(face, center - eye.center, eye)
                                    if (blink > .8f) drawCircle(shine.copy(.57f), .025f * r,
                                        center - Offset(.022f * r, .07f * r))
                                }
                            }
                            drawArc(shine.copy(.86f), 0f, 180f, false, orbit.topLeft, orbit.size, style = stroke)
                            if (sin(phase - 1f) >= 0f) moon()
                        }
                    }
                }
            }
        })
    }
}
