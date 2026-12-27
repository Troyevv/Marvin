package dev.marvin.app

import android.content.res.AssetManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import android.util.LruCache
import org.json.JSONObject

internal const val DOT = "dot"
internal const val PET_KEY = "home.character"

internal data class Resident(val id: String, val name: String, val role: String)

internal object Residents {
    val all = listOf(
        Resident(DOT, "Dot", "Брифинг и события"),
        Resident("koda", "Кода", "Программирование"),
        Resident("iva", "Ива", "Инженерия"),
        Resident("orbi", "Орби", "Навигация"),
        Resident("nimi", "Ними", "Диагностика"),
        Resident("sol", "Соль", "Растения"),
        Resident("mira", "Мира", "Архив"),
        Resident("rin", "Рин", "Музыка"),
        Resident("sei", "Сэй", "Чай")
    )
    fun resolve(id: String?) = all.firstOrNull { it.id == id } ?: all.first()

    private val portraits = LruCache<String, Bitmap>(8)
    fun portrait(assets: AssetManager, pet: Resident): Bitmap {
        portraits.get(pet.id)?.let { return it }
        val bitmap = assets.open("${pet.id}/portrait.png").use { requireNotNull(BitmapFactory.decodeStream(it)) }
        portraits.put(pet.id, bitmap)
        return bitmap
    }
}

internal data class PetFrame(val page: String, val x: Int, val y: Int, val w: Int, val h: Int,
                             val anchor: Int, val rowHeight: Int, val rowWidth: Int, val duration: Long)

/** Desktop's row calibration keeps feet and the horizontal anchor stable between poses. */
internal class PetBook(private val assets: AssetManager, pet: Resident) {
    private val manifest = assets.open("${pet.id}/resident.json").bufferedReader().use { JSONObject(it.readText()) }
    private val clips = manifest.getJSONObject("clips")
    private val pages = manifest.getJSONArray("pages")
    private val cells = manifest.getJSONArray("frames")
    private val hobbies = manifest.getJSONArray("hobbies")
    private val sheets = LruCache<String, ImageBitmap>(2)

    fun sheet(frame: PetFrame): ImageBitmap {
        sheets.get(frame.page)?.let { return it }
        val sheet = assets.open(frame.page).use { requireNotNull(BitmapFactory.decodeStream(it)) }
            .asImageBitmap()
        sheets.put(frame.page, sheet)
        return sheet
    }

    val id = pet.id
    val profile = assets.open("profiles.json").bufferedReader().use { JSONObject(it.readText()) }
    val habitat = profile.getJSONObject("habitat").getJSONObject(id)
    val traits = profile.getJSONObject("temperament").getJSONObject(id)
    val walker = id == "sol" || id == "iva"
    val count = hobbies.length()
    val scenes = List(count) { hobbies.getJSONObject(it) } +
        listOf(manifest.getJSONObject("rare"), manifest.getJSONObject("rareAlt"))
    val catalogue: Map<String, String> = buildMap {
        val known = manifest.getJSONArray("catalog")
        for (i in 0 until known.length()) {
            val item = known.getJSONObject(i)
            val label = item.getString("label").split(" · ").distinct().joinToString(" · ")
            put(item.getString("clip"), label)
        }
        val extra = mapOf("hello" to "Приветствие", "welcome" to "С возвращением",
            "deadpan" to "Невозмутимость", "shrug" to "Пожимает плечами", "listen" to "Прислушивается",
            "outage" to "Связь прервалась", "rest_sleepLoop" to "Сон", "rest_sleepShift" to "Ворочается во сне")
        for (name in clips.keys()) if (name !in this) put(name, extra.getValue(name))
    }
    fun clip(name: String): List<PetFrame> {
        val sequence = clips.getJSONArray(name)
        return List(sequence.length()) { i ->
            val exposure = sequence.getJSONArray(i)
            val cell = cells.getJSONArray(exposure.getInt(0))
            PetFrame(pages.getJSONObject(cell.getInt(0)).getString("file"),
                cell.getInt(1), cell.getInt(2), cell.getInt(3), cell.getInt(4),
                cell.getInt(5), cell.getInt(6), cell.getInt(7), exposure.getLong(1))
        }
    }

    fun activity(index: Int, seed: Int): List<PetFrame> = buildList {
        val action = scenes[index]
        fun section(part: String) = clip(action.getJSONObject(part).getString("clip"))
        fun part(item: JSONObject) = clip(item.getString("clip"))
        val random = kotlin.random.Random(seed)
        addAll(section("setup"))
        if (action.has("reveal")) {
            addAll(section("reveal"))
        } else {
            val beats = action.getJSONArray("beats")
            val accents = action.getJSONArray("accents")
            val duration = action.getJSONArray("seconds")
            val budget = 1000L * random.nextInt(duration.getInt(0), duration.getInt(1) + 1)
            var remaining = budget
            var beat = 0
            while (remaining > 0) {
                val track = when {
                    beat % 5 == 4 -> section("review")
                    beat % 4 == 3 && accents.length() > 0 -> part(accents.getJSONObject(random.nextInt(accents.length())))
                    else -> part(beats.getJSONObject(beat % beats.length()))
                }
                addAll(track)
                val pause = random.nextLong(340, 940)
                add(last().copy(duration = pause))
                remaining -= track.sumOf { it.duration } + pause
                beat++
            }
        }
        val endings = action.getJSONArray("finish")
        addAll(part(endings.getJSONObject(random.nextInt(endings.length()))))
        addAll(section("away"))
    }
}
