package dev.marvin.app

import android.content.Context
import android.graphics.*

private fun picture(w: Int, h: Int, paint: Canvas.(Paint) -> Unit): Bitmap {
    val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
    Canvas(bitmap).paint(Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG))
    return bitmap
}

internal fun dotPicture(color: Int) = picture(144, 144) { brush ->
    brush.shader = RadialGradient(49f, 27f, 120f, Color.WHITE, color, Shader.TileMode.CLAMP)
    drawCircle(72f, 72f, 69f, brush)
    brush.shader = null
    brush.color = 0xff102134.toInt()
    for (x in listOf(46f, 98f)) drawCircle(x, 73f, 9f, brush)
}

internal fun powerPicture(level: Int?, color: Int) = picture(340, 12) { brush ->
    if (level != null) {
        brush.color = color
        brush.alpha = 48
        drawRoundRect(0f, 0f, 340f, 12f, 6f, 6f, brush)
        brush.alpha = 255
        drawRoundRect(0f, 0f, level * 3.4f, 12f, 6f, 6f, brush)
    }
}

internal fun trendPicture(values: List<Int?>, color: Int) = picture(640, 90) { brush ->
    brush.color = color
    brush.strokeWidth = 4f
    brush.strokeCap = Paint.Cap.ROUND
    val area = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        shader = LinearGradient(0f, 0f, 0f, 90f, color and 0x00ffffff or 0x66000000,
            color and 0x00ffffff, Shader.TileMode.CLAMP)
    }
    var prev: PointF? = null
    values.forEachIndexed { index, value ->
        if (value == null) prev = null
        else {
            val x = 3f + index * 634f / values.lastIndex.coerceAtLeast(1)
            val y = 87f - value * .84f
            prev?.let {
                drawPath(Path().apply {
                    moveTo(it.x, 90f)
                    lineTo(it.x, it.y)
                    lineTo(x, y)
                    lineTo(x, 90f)
                    close()
                }, area)
                drawLine(it.x, it.y, x, y, brush)
            } ?: drawPoint(x, y, brush)
            prev = PointF(x, y)
        }
    }
}

// The widget host gets one bounded still per scene, never the atlas or an animation timer.
private data class SceneKey(val pet: Resident, val phase: Daylight, val reaction: Reaction?, val amber: Boolean)
private var lastRoom: Pair<SceneKey, Bitmap>? = null

@Synchronized
internal fun roomPicture(context: Context, data: WidgetData, color: Int): Bitmap {
    if (data.pet.id == DOT) return dotPicture(color)
    val key = SceneKey(data.pet, data.phase, data.reaction, data.amber)
    lastRoom?.takeIf { it.first == key }?.let { return it.second }
    return picture(330, 220) { brush ->
        val room = RoomArt.sheet(context.resources)
        val bg = if (data.amber) 0xff20170f.toInt() else 0xff101c2b.toInt()
        clipPath(Path().apply { addRoundRect(0f, 0f, 330f, 220f, 26f, 26f, Path.Direction.CW) })
        drawBitmap(room, roomRect(room, data.phase), Rect(0, 0, 330, 220), brush)
        brush.shader = LinearGradient(0f, 0f, 120f, 0f, bg, Color.TRANSPARENT, Shader.TileMode.CLAMP)
        drawRect(0f, 0f, 330f, 220f, brush)
        brush.shader = null
        val f = PetStory(PetBook(context.assets, data.pet)).snapshot(data.phase, data.reaction)
        val source = context.assets.open(f.page).use {
            BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = 2 })
        }
        val left = 194f - 143f * f.anchor / f.rowWidth
        drawBitmap(requireNotNull(source), Rect(f.x / 2, f.y / 2, (f.x + f.w) / 2, (f.y + f.h) / 2),
            RectF(left, 196f - 143f * f.h / f.rowHeight, left + 143f * f.w / f.rowWidth, 196f), brush)
    }.also { lastRoom = key to it }
}
