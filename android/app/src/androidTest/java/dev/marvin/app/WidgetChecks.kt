package dev.marvin.app

import android.app.Instrumentation
import android.widget.FrameLayout
import android.widget.TextView
import org.json.JSONArray

internal fun Instrumentation.checkWidgets() {
    check(listOf(0, 5, 6, 10, 11, 17, 18, 22, 23).map(::daylight).map { it.ordinal } ==
        listOf(3, 3, 0, 0, 1, 1, 2, 2, 3))
    val now = System.currentTimeMillis() / 1000.0
    val inbox = InboxState("mine", true, unread = 3)
    val book = ReaderState(true, "profile", "id", obj("generated" to now, "valid_until" to now + 120,
        "cards" to JSONArray().put(obj("body" to "Private text"))))
    val tablet = Peer("Private tablet", "Owner", true, false, "tablet", false, "tablet", null,
        obj("fresh" to true, "latest" to obj("observed" to now, "battery" to 12, "charging" to false)))
    val job = TaskRow("Private task", "running", "", "", null, now)
    val pc = Peer("Private PC", "Owner", true, false, "pc", true, "windows", null,
        tasks = PcTasks("ready", 200, listOf(job)))
    val info = obj("fresh" to true, "latest" to obj("observed" to now, "cpu" to 0, "ram" to 46, "cpu_c" to 51),
        "trend" to JSONArray().put(obj("cpu" to 7)).put(org.json.JSONObject.NULL).put(obj("cpu" to 11)))
    val base = Live("online", listOf(pc), true, serverMetrics = info, briefing = book, inboxKey = "mine", inboxSupported = true,
        exchange = ExchangeTime((now * 1000).toLong() - 120000, 50L))
    val full = base.copy(peers = listOf(pc, tablet))
    val offline = Live("Нет связи")
    fun data(state: Live, elapsed: Long = 100L, time: Double = now) =
        widgetData(state, inbox, false, Residents.resolve("koda"), "phone", 82, null, time, elapsed)
    val online = data(full)
    check(online.stamp == "Обмен · " + clockLabel(base.exchange!!.wall / 1000.0))
    check(!data(full.copy(exchange = null)).online)
    check(!data(full, elapsed = 49L).online)
    check(data(full, elapsed = 90049L).online)
    check(data(full, elapsed = 90050L).let { !it.online && it.tablet == null && it.phone == 82 && it.unread == null })
    check(online.phone == 82 && online.tablet == 12 && online.unread == 3 && online.tasks == 1)
    check("Private" !in online.toString() && "Owner" !in online.toString())
    check(online.trend == listOf(7, null, 11) && online.metrics == listOf(0, 46, null))
    check(online.briefing.endsWith("1 карточка") && online.headline == "Планшет · 12%")
    check(data(full, elapsed = 200L).tasks == null)
    check(data(full, time = now + 91).let { it.tablet == null && it.heat == null && it.trend.isEmpty() })
    check(data(full.copy(inboxKey = "other")).let {
        it.unread == null && it.tasks == null && it.tablet == null && "карточка" !in it.briefing
    })
    check(data(offline).let { it.phone == 82 && it.tablet == null && it.unread == null && it.tasks == null })
    check(full.nextCue(base, now, 100)?.reaction == Reaction.POWER)
    val lost = offline.copy(cue = offline.nextCue(base))
    check(lost.cue?.reaction == Reaction.LOST && base.nextCue(lost)?.reaction == Reaction.BACK)
    check(base.nextCue(base.copy(briefing = book.copy(revision = null)))?.reaction == Reaction.BRIEF)
    check(base.nextCue(base.copy(inboxKey = "other")) == null)
    for (status in listOf("succeeded", "failed")) {
        val after = base.copy(peers = listOf(pc.copy(tasks = PcTasks("ready", 200, listOf(job.copy(state = status))))))
        check(after.nextCue(base, now, 100)?.reaction == if (status == "succeeded") Reaction.DONE else Reaction.FAILED)
        check(after.nextCue(after, now, 100) == null)
    }
    for (card in Card.entries) {
        val views = listOf(online, data(offline).copy(amber = true)).map { widgetView(targetContext, card, it) }
        runOnMainSync {
            val parent = FrameLayout(targetContext)
            val root = views.first().apply(targetContext, parent)
            check(root.hasOnClickListeners())
            views.last().reapply(targetContext, root)
            if (card == Card.HOME) {
                check(root.findViewById<TextView>(R.id.value1).text == "—")
                check(root.findViewById<TextView>(R.id.value2).text == "—")
            }
        }
    }
}
