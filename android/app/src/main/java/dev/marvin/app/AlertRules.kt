package dev.marvin.app

internal data class HomeEvent(val source: String, val title: String, val detail: String,
                              val job: Boolean, val success: Boolean, val at: Long)
internal data class Completion(val title: String, val state: String, val updated: Double)

internal class AlertRules {
    private val open = mutableSetOf<Pair<String, String>>()
    private val seen = mutableMapOf<String, Set<Completion>>()

    fun reset(jobs: Boolean) {
        if (jobs) seen.clear() else open.clear()
    }

    fun retain(metrics: Set<String>, jobs: Set<String>) {
        open.removeAll { it.first !in metrics }
        seen.keys.retainAll(jobs)
    }

    fun readings(source: String, label: String, sample: Map<String, Double>, charging: Boolean?, at: Long): List<HomeEvent> {
        val events = mutableListOf<HomeEvent>()
        fun test(field: String, threshold: Int, title: String, unit: String, low: Boolean = false) {
            val key = source to field
            val n = sample[field]?.takeIf(Double::isFinite) ?: return
            val delta = if (low) threshold - n else n - threshold
            if (low && charging == true || delta <= -5) open.remove(key)
            else if (delta >= 0 && (!low || charging == false) && open.add(key)) {
                val value = kotlin.math.round(n).toInt()
                events.add(HomeEvent(source, label, "$title · $value$unit", false, false, at))
            }
        }
        test("battery", 15, "Низкий заряд", "%", low = true)
        test("disk", 90, "Занято на диске", "%")
        test("cpu_c", 90, "Нагрев процессора", " °C")
        test("gpu_c", 90, "Нагрев видеокарты", " °C")
        test("battery_c", 45, "Нагрев батареи", " °C")
        return events
    }

    fun tasks(source: String, label: String, rows: List<Completion>, at: Long): List<HomeEvent> {
        // Windows sends a bounded live snapshot without job IDs. Never replay the initial history.
        val terminal = rows.filter { it.state in setOf("succeeded", "failed", "interrupted") }.toSet()
        val previous = seen.put(source, terminal) ?: return emptyList()
        return (terminal - previous).filter { at / 1000.0 - it.updated in -10.0..90.0 }.map {
            val status = when (it.state) {
                "succeeded" -> "Готово"
                "interrupted" -> "Прервано"
                else -> "Ошибка"
            }
            HomeEvent(source, label, it.title + " · " + status, true, it.state == "succeeded", at)
        }
    }
}
