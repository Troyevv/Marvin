package dev.marvin.app

import kotlin.math.abs
import kotlin.math.sin
import kotlin.random.Random

internal data class Pose(val frame: PetFrame, val title: String, val x: Float = 0f, val lift: Float = 0f,
                         val mirror: Boolean = false)

// As on Desktop, pause at the hand pose and finish the current activity before starting another.
// The deterministic seed allows a paused scene to resume without saving images or user content.
internal class PetStory(private val book: PetBook) {
    private val routine = when (book.id) {
        "koda" -> listOf("console", "coffee", "book", "biscuit")
        "iva" -> listOf("plans", "assembly", "part")
        "orbi" -> listOf("chart", "radar", "radio")
        "nimi" -> listOf("calibration", "data", "hologram")
        "sol" -> listOf("seeds", "garden", "pear")
        "mira" -> listOf("archive", "bookmark", "letter")
        "rin" -> listOf("tuning", "beat", "cookie")
        else -> listOf("leaves", "brew", "tea")
    }.map { name -> book.scenes.indexOfFirst { it.getString("id") == name } }

    fun snapshot(phase: Daylight, reaction: Reaction?): PetFrame {
        val frames = when {
            reaction != null -> book.clip(reaction.clip)
            phase == Daylight.NIGHT -> book.clip("sleepLoop")
            else -> {
                val job = book.scenes[firstScene(phase)]
                book.clip(job.getJSONArray("beats").getJSONObject(0).getString("clip"))
            }
        }
        return frames[frames.size / 2]
    }

    private fun firstScene(phase: Daylight) = when (book.id) {
        "koda", "iva" -> listOf(1, 0, 2)
        "orbi", "rin" -> listOf(2, 1, 0)
        "mira" -> listOf(1, 2, 0)
        else -> listOf(0, 1, 2)
    }[phase.ordinal]

    fun episode(number: Int, phase: Daylight = Daylight.DAY): List<Pose> = buildList {
        val random = Random(number + book.id.hashCode())
        fun play(clip: String, label: String) {
            addAll(book.clip(clip).map { Pose(it, label) })
        }
        if (phase == Daylight.NIGHT) {
            if (number == 0) play("sleepIn", "Укладывается")
            repeat(4) { play("sleepLoop", "Спит") }
            play("sleepShift", "Спит")
            return@buildList
        }
        if (number == 0) play("hello", "Здоровается")
        val idle = book.traits.getJSONArray("idle")
        play(idle.getString(random.nextInt(idle.length())), "Отдыхает")
        if (number % 9 == 8) {
            play("rest_sleepIn", "Укладывается")
            repeat(3) { play("rest_sleepLoop", "Спит") }
            play("rest_sleepShift", "Спит")
            play("rest_wake", "Просыпается")
        }
        val index = if (number % 10 == 9) book.count + (number / 10) % 2 else {
            val first = firstScene(phase)
            routine[(routine.indexOf(first) + number) % routine.size]
        }
        val job = book.scenes[index]
        val spot = if (index >= book.count) 0f else book.habitat.getJSONArray("spots").getInt(index).toFloat()
        if (spot != 0f) addAll(cross(0f, spot))
        val label = job.getString("title")
        addAll(book.activity(index, number).map { Pose(it, label, spot) })
        if (spot != 0f) addAll(cross(spot, 0f))
        play("quiet", "Отдыхает")
        play("life_rest", "Отдыхает")
    }

    private fun cross(from: Float, to: Float) = buildList {
        val side = if (to > from) "Right" else "Left"
        val gaze = book.clip("gaze$side")
        val cycle = if (book.walker) book.clip("walk$side") else listOf(gaze[3])
        val title = if (book.walker) "Идёт к столу" else "Перелетает"
        val height = if (book.walker) 0f else 5f
        val steps = if (book.walker) cycle.size * 2 else 24
        val span = abs(to - from)
        gaze.take(3).forEachIndexed { i, frame ->
            add(Pose(frame.copy(duration = 90), title, from, height * i / 2))
        }
        repeat(steps) { i ->
            val t = (i + 1f) / steps
            val x = from + (to - from) * t * t * (3 - 2 * t)
            val frame = cycle[i % cycle.size]
            val speed = if (book.walker) frame.duration else (36 * span).toLong()
            add(Pose(frame.copy(duration = speed), title, x, height * (1f + .16f * sin(t * Math.PI).toFloat()),
                mirror = book.walker && to > from))
        }
        gaze.takeLast(3).forEachIndexed { i, frame ->
            add(Pose(frame.copy(duration = 90), title, to, height * (2 - i) / 2))
        }
    }
}
