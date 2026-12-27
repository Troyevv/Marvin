package dev.marvin.app

import android.content.res.Resources
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import kotlinx.coroutines.*
import kotlin.math.roundToInt

@Volatile internal var watchingPet = false

internal val LocalPet = compositionLocalOf { Residents.all.first() }

internal object RoomArt {
    private var atlas: Bitmap? = null
    @Synchronized fun sheet(resources: Resources): Bitmap = atlas ?:
        BitmapFactory.decodeResource(resources, R.drawable.pet_room).also { atlas = it }
}

internal fun roomRect(atlas: Bitmap, phase: Daylight): android.graphics.Rect {
    val w = atlas.width / 2
    val h = atlas.height / 2
    val x = phase.ordinal % 2 * w
    val y = phase.ordinal / 2 * h
    return android.graphics.Rect(x + 3, y + 3, x + w - 3, y + h - 3)
}

private data class Drawing(val sheet: ImageBitmap, val pose: Pose)

@Composable
internal fun PetStage(pet: Resident, modifier: Modifier, cue: Cue? = null, preview: String? = null,
                      interactive: Boolean = true, tv: Boolean = false, label: (String) -> Unit = {}) {
    val context = LocalContext.current
    val assets = context.assets
    val ink = MaterialTheme.colorScheme.background
    val labelNow by rememberUpdatedState(label)
    var visible by remember { mutableStateOf(false) }
    val playing = visible && LocalWindowInfo.current.isWindowFocused
    if (interactive) DisposableEffect(playing) {
        watchingPet = playing
        onDispose { watchingPet = false }
    }
    val phase by produceState(daylight(), playing) {
        while (playing) {
            value = daylight()
            delay(60000 - System.currentTimeMillis() % 60000)
        }
    }
    val room by produceState<Bitmap?>(null) {
        value = withContext(Dispatchers.IO) { RoomArt.sheet(context.resources) }
    }
    val book by produceState<PetBook?>(null, pet) {
        value = withContext(Dispatchers.IO) { PetBook(assets, pet) }
    }
    val current = book?.takeIf { it.id == pet.id }
    val drawing = remember(pet) { mutableStateOf<Drawing?>(null) }
    var bonus by remember(pet) { mutableIntStateOf(0) }
    // A changed percentage or another poll must not restart the pose.
    val signal = cue?.takeIf { android.os.SystemClock.elapsedRealtime() - it.at < 15000 }
    var handled by remember(pet) { mutableLongStateOf(-1L) }
    var tapped by remember(pet) { mutableIntStateOf(0) }
    var episode by remember(pet, phase) { mutableIntStateOf(0) }
    LaunchedEffect(current, playing, phase, cue?.at, bonus, preview) {
        val pack = current ?: return@LaunchedEffect
        if (!playing) return@LaunchedEffect
        val story = PetStory(pack)
        val animate = android.animation.ValueAnimator.areAnimatorsEnabled()
        val night = phase == Daylight.NIGHT
        suspend fun show(sequence: List<Pose>) {
            var title = ""
            for (p in if (animate) sequence else listOf(sequence[sequence.size / 2])) {
                val sheet = withContext(Dispatchers.IO) { pack.sheet(p.frame) }
                drawing.value = Drawing(sheet, p)
                if (title != p.title) {
                    title = p.title
                    labelNow(title)
                }
                if (!animate) awaitCancellation()
                delay(p.frame.duration)
            }
        }
        suspend fun clip(key: String) {
            val name = pack.catalogue.getValue(key)
            show(pack.clip(key).map { Pose(it, name) })
        }
        if (preview != null && preview in pack.catalogue) {
            while (isActive) {
                clip(preview)
                delay(500)
            }
        }
        if (signal != null && signal.at != handled) {
            handled = signal.at
            if (night) clip("wake")
            clip(signal.reaction.clip)
            if (signal.reaction == Reaction.POWER) clip("think")
            if (night) clip("sleepIn")
        }
        if (tapped != bonus) {
            tapped = bonus
            if (night) clip("wake")
            val i = pack.count + (bonus - 1) % 2
            val name = pack.scenes[i].getString("title")
            show(pack.activity(i, bonus).map { Pose(it, name) })
            if (night) clip("sleepIn")
        }
        while (isActive) {
            show(story.episode(episode, phase))
            episode++
        }
    }

    val loaded by remember(drawing) { derivedStateOf { drawing.value != null } }
    val hint = if (loaded && !interactive && !tv) Modifier.semantics {
        contentDescription = "Анимация · " + pet.name
    } else Modifier
    Box(modifier.then(hint).clipToBounds().onGloballyPositioned { visible = !it.boundsInWindow().isEmpty }) {
        Canvas(Modifier.matchParentSize()) {
            val bitmap = room ?: return@Canvas
            val rect = roomRect(bitmap, phase)
            drawImage(bitmap.asImageBitmap(), IntOffset(rect.left, rect.top), IntSize(rect.width(), rect.height()),
                IntOffset.Zero, IntSize(size.width.toInt(), size.height.toInt()))
            if (tv) {
                drawRect(Brush.horizontalGradient(0f to ink, .19f to Color.Transparent,
                    .81f to Color.Transparent, 1f to ink))
                drawRect(Brush.verticalGradient(0f to ink, .25f to Color.Transparent,
                    .82f to Color.Transparent, 1f to ink))
            } else if (interactive) {
                drawRect(Brush.horizontalGradient(listOf(ink.copy(.77f), Color.Transparent), endX = size.width * .66f))
                drawRect(Brush.verticalGradient(0f to ink, .31f to Color.Transparent, .85f to Color.Transparent, 1f to ink))
            }
        }
        if (!loaded) Portrait(pet, Modifier.align(androidx.compose.ui.Alignment.Center)
            .fillMaxWidth(.42f).fillMaxHeight(.60f))
        Canvas(Modifier.matchParentSize().graphicsLayer()) {
            val (sheet, pose) = drawing.value ?: return@Canvas
            val f = pose.frame
            val unit = minOf(size.width * .39f, size.height * .61f)
            val center = size.width * ((if (interactive) .673f else .5f) + pose.x * .054f)
            val floor = size.height * .893f - unit * pose.lift / 100
            val w = unit * f.w / f.rowWidth
            val h = unit * f.h / f.rowHeight
            val left = center - unit * f.anchor / f.rowWidth
            drawOval(Color.Black.copy(.28f), Offset(center - unit * .28f, size.height * .88f),
                androidx.compose.ui.geometry.Size(unit * .56f, unit * .07f))
            scale(if (pose.mirror) -1f else 1f, 1f, Offset(center, floor)) {
                drawImage(sheet, IntOffset(f.x, f.y), IntSize(f.w, f.h),
                    IntOffset(left.roundToInt(), (floor - h).roundToInt()), IntSize(w.roundToInt(), h.roundToInt()),
                    filterQuality = FilterQuality.Low)
            }
        }
        if (interactive) Spacer(Modifier.align(androidx.compose.ui.Alignment.BottomEnd)
            .fillMaxWidth(.56f).fillMaxHeight(.8f).semantics { contentDescription = pet.name }
            .clickable(onClickLabel = "Редкая сцена") { bonus++ })
    }
}
