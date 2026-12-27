package dev.marvin.app

import android.os.SystemClock
import org.json.JSONObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.roundToInt

internal enum class Daylight { DAWN, DAY, EVENING, NIGHT }

internal fun daylight(hour: Int = java.time.LocalTime.now().hour) = when (hour) {
    in 6..10 -> Daylight.DAWN
    in 11..17 -> Daylight.DAY
    in 18..22 -> Daylight.EVENING
    else -> Daylight.NIGHT
}

internal fun clockLabel(seconds: Double): String {
    val local = Instant.ofEpochSecond(seconds.toLong()).atZone(ZoneId.systemDefault())
    val today = local.toLocalDate() == java.time.LocalDate.now()
    return local.format(DateTimeFormatter.ofPattern(if (today) "HH:mm" else "dd.MM HH:mm"))
}

internal fun JSONObject?.fresh(at: Double): JSONObject? = this?.takeIf { it.optBoolean("fresh") }
    ?.optJSONObject("latest")?.takeIf { at - it.optDouble("observed") in -10.0..90.0 }

internal fun JSONObject?.percent(field: String) = this?.optDouble(field)?.takeIf { it in 0.0..100.0 }?.roundToInt()
internal fun JSONObject.temperature(at: Double) = optDouble("cpu_c").takeIf {
    it.isFinite() && (!has("cpu_c_observed") || at - optDouble("cpu_c_observed") in -10.0..90.0)
}?.roundToInt()

internal fun Live.editionLabel(): String {
    if (!online) return "Ждём подключения"
    if (briefing.profile == null) return "Нет выпуска"
    val edition = briefing.edition ?: return "Нет выпуска"
    val time = edition.optDouble("generated").takeIf(Double::isFinite) ?: return "Нет выпуска"
    val n = edition.optJSONArray("cards")?.length() ?: return "Нет выпуска"
    if (edition.optDouble("valid_until") <= System.currentTimeMillis() / 1000.0) return "Архив · " + clockLabel(time)
    val word = when {
        n % 100 in 11..14 -> "карточек"
        n % 10 == 1 -> "карточка"
        n % 10 in 2..4 -> "карточки"
        else -> "карточек"
    }
    return clockLabel(time) + " · $n $word"
}

internal enum class Reaction(val caption: String, val clip: String) {
    LOST("Нет связи", "think"), BACK("Снова в сети", "welcome"), BRIEF("Брифинг готов", "hello"),
    POWER("Низкий заряд", "gazeLeft"), HOT("Перегрев", "think"),
    DONE("Задача готова", "success"), FAILED("Сбой задачи", "error")
}

internal data class Cue(val reaction: Reaction, val detail: String = "", val at: Long = SystemClock.elapsedRealtime())

// Live snapshots already honour the server's signed profile and sharing boundaries.
// A persistent warning may change its number without replaying the animation on each poll.
internal fun Live.warning(now: Double): Pair<Reaction, String>? {
    if (!online) return null
    val temp = serverMetrics.fresh(now)?.temperature(now)
    if (temp != null && temp >= 90) return Reaction.HOT to "Сервер · $temp °C"
    for (peer in peers) {
        if (!peer.online || peer.kind !in listOf("phone", "tablet")) continue
        val last = peer.metrics.fresh(now) ?: continue
        val name = if (peer.kind == "phone") "Телефон" else "Планшет"
        val heat = last.optDouble("battery_c")
        if (heat.isFinite() && heat >= 45) return Reaction.HOT to "$name · ${heat.roundToInt()} °C"
        val charge = last.percent("battery") ?: continue
        if (charge <= 15 && last.opt("charging") == false) return Reaction.POWER to "$name · $charge%"
    }
    return null
}

internal fun Live.nextCue(previous: Live, now: Double = System.currentTimeMillis() / 1000.0,
                          elapsed: Long = SystemClock.elapsedRealtime()): Cue? {
    val old = previous.cue
    if (!online) return if (old?.reaction == Reaction.LOST) old else Cue(Reaction.LOST, at = elapsed)
    val same = previous.online && previous.inboxKey == inboxKey && previous.briefing.profile == briefing.profile
    warning(now)?.let { (reaction, detail) ->
        return if (same && old?.reaction == reaction) old.copy(detail = detail) else Cue(reaction, detail, elapsed)
    }
    if (!same) return if (old?.reaction == Reaction.LOST) Cue(Reaction.BACK, at = elapsed) else null
    if (briefing.profile != null && briefing.edition != null && briefing.revision != previous.briefing.revision)
        return Cue(Reaction.BRIEF, at = elapsed)
    for (peer in peers) {
        val tasks = peer.tasks?.takeIf { peer.online && it.status == "ready" && it.until > elapsed } ?: continue
        val before = previous.peers.firstOrNull { it.id == peer.id && it.online }?.tasks
            ?.takeIf { it.status == "ready" } ?: continue
        val done = tasks.rows.firstOrNull { row ->
            row.state in setOf("failed", "interrupted", "succeeded") && now - row.updated in -10.0..90.0 &&
                before.rows.none { it.updated == row.updated && it.state == row.state && it.title == row.title }
        } ?: continue
        return Cue(if (done.state == "succeeded") Reaction.DONE else Reaction.FAILED, at = elapsed)
    }
    return old?.takeIf { it.reaction !in setOf(Reaction.HOT, Reaction.POWER) && elapsed - it.at < 15000 }
}
