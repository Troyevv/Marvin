package dev.marvin.app

import android.content.res.AssetManager
import android.graphics.BitmapFactory
import org.json.JSONObject

internal fun checkPetPacks(assets: AssetManager) {
    val index = assets.open("index.json").bufferedReader().use { JSONObject(it.readText()) }.getJSONObject("residents")
    val pets = Residents.all.filterNot { it.id == DOT }
    check(pets.map { it.id }.toSet() == index.keys().asSequence().toSet())
    check(Residents.resolve("unknown").id == DOT)
    val dimensions = mutableMapOf<String, Pair<Int, Int>>()
    for (pet in pets) {
        val resident = index.getJSONObject(pet.id)
        check(resident.getString("name") == pet.name)
        check(Residents.portrait(assets, pet).width > 0)
        val book = PetBook(assets, pet)
        check(book.catalogue.size == resident.getInt("clips"))
        val poses = mutableSetOf<PetFrame>()
        for ((key, label) in book.catalogue) {
            val clip = book.clip(key)
            check(label.isNotBlank() && clip.isNotEmpty())
            for (frame in clip) {
                val (width, height) = dimensions.getOrPut(frame.page) {
                    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    assets.open(frame.page).use { BitmapFactory.decodeStream(it, null, options) }
                    options.outWidth to options.outHeight
                }
                check(frame.duration > 0 && frame.anchor in 0..frame.w)
                check(frame.rowHeight > 0 && frame.rowWidth > 0 && frame.w > 0 && frame.h > 0)
                check(frame.x >= 0 && frame.y >= 0 && frame.x + frame.w <= width && frame.y + frame.h <= height)
                poses += frame.copy(duration = 1)
            }
        }
        val manifest = assets.open(resident.getString("manifest")).bufferedReader().use { JSONObject(it.readText()) }
        val frames = manifest.getJSONArray("frames")
        val pages = manifest.getJSONArray("pages")
        check(frames.length() == resident.getInt("frames"))
        val clips = manifest.getJSONObject("clips")
        val used = clips.keys().asSequence().flatMap { name ->
            val clip = clips.getJSONArray(name)
            (0 until clip.length()).map { clip.getJSONArray(it).getInt(0) }
        }.toSet()
        check(poses.size == used.size)
        for (i in 0 until frames.length()) {
            val frame = frames.getJSONArray(i)
            val page = pages.getJSONObject(frame.getInt(0))
            check(frame.getInt(1) + frame.getInt(3) <= page.getInt("width"))
            check(frame.getInt(2) + frame.getInt(4) <= page.getInt("height"))
        }
        Reaction.entries.forEach { check(book.clip(it.clip).isNotEmpty()) }
        val story = PetStory(book)
        Daylight.entries.forEach { check(story.episode(0, it).isNotEmpty()) }
        check(story.episode(1, Daylight.NIGHT).all { it.title == "Спит" })
        repeat(24) { episode ->
            val posesForEpisode = story.episode(episode)
            check(posesForEpisode.isNotEmpty() && posesForEpisode.all { it.x in -1f..1f && it.frame.duration > 0 })
            check(posesForEpisode == story.episode(episode))
        }
    }
}
