package dev.marvin.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.BatteryManager
import android.os.SystemClock
import android.widget.RemoteViews
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import android.app.AlarmManager
import java.util.concurrent.atomic.AtomicBoolean

private const val STALE_MS = 90_000L

internal const val WIDGET_HOME = "dev.marvin.app.HOME"
internal const val WIDGET_SERVER = "dev.marvin.app.SERVER"
internal const val WIDGET_BRIEF = "dev.marvin.app.BRIEF"
internal const val WIDGET_TASKS = "dev.marvin.app.TASKS"

abstract class MarvinWidget : AppWidgetProvider() {
    override fun onReceive(context: Context, intent: Intent) {
        val pending = goAsync()
        Widgets.refresh(context) { pending.finish() }
    }
}

class HouseWidget : MarvinWidget()
class PowerWidget : MarvinWidget()
class ServerWidget : MarvinWidget()
class BriefWidget : MarvinWidget()

internal enum class Card(val provider: Class<out MarvinWidget>, val layout: Int, val action: String) {
    HOME(HouseWidget::class.java, R.layout.widget_house, WIDGET_HOME),
    POWER(PowerWidget::class.java, R.layout.widget_power, WIDGET_HOME),
    SERVER(ServerWidget::class.java, R.layout.widget_server, WIDGET_SERVER),
    BRIEF(BriefWidget::class.java, R.layout.widget_brief, WIDGET_BRIEF)
}

// The launcher receives just the fields it draws. No profile, titles, IDs, reply or briefing text.
internal data class WidgetData(
    val online: Boolean, val amber: Boolean, val phase: Daylight, val pet: Resident,
    val headline: String, val stamp: String, val count: String, val tasks: Int?, val unread: Int?,
    val briefing: String, val phone: Int?, val tablet: Int?, val metrics: List<Int?>,
    val heat: Int?, val measured: String?, val trend: List<Int?>, val reaction: Reaction? = null
)

internal fun widgetData(state: Live, inbox: InboxState, amber: Boolean, pet: Resident,
                        localKind: String, power: Int?, last: String?, now: Double, elapsed: Long): WidgetData {
    val exchange = state.exchange
    if (state.online && (exchange == null || elapsed - exchange.elapsed !in 0L until STALE_MS)) {
        return widgetData(Live("Нет свежих данных"), inbox, amber, pet, localKind, power, last, now, elapsed)
    }
    if (state.online && state.inboxKey.isNotEmpty() && state.inboxKey != inbox.scope) {
        // Inbox.bind has already switched owners while the next authenticated poll is being assembled.
        return widgetData(Live("Смена профиля"), inbox, amber, pet, localKind, power, null, now, elapsed)
    }
    val peers = if (state.online) state.peers else emptyList()
    val mine = peers.firstOrNull { it.self }?.kind ?: localKind
    fun charge(kind: String): Int? {
        if (mine == kind) return power?.takeIf { it in 0..100 }
        return peers.filter { it.online && it.kind == kind }.mapNotNull { it.metrics.fresh(now).percent("battery") }.minOrNull()
    }
    val personal = state.online && state.inboxKey.isNotEmpty() && state.inboxKey == inbox.scope
    val jobs = peers.filter { it.online }.mapNotNull { it.tasks }
    val tasks = jobs.takeIf { personal && it.isNotEmpty() && it.all { group ->
        group.status == "ready" && group.until > elapsed
    } }?.sumOf { group -> group.rows.count { it.active } }
    val unread = inbox.unread.takeIf { personal && inbox.enabled && state.inboxSupported }
    val server = state.serverMetrics?.takeIf { state.online }
    val latest = server.fresh(now)
    val trend = server?.optJSONArray("trend")?.takeIf { latest != null }
    val cue = state.cue?.takeIf { elapsed - it.at < 15000 && it.reaction !in setOf(Reaction.HOT, Reaction.POWER) }
    val warning = state.warning(now)
    val headline = when {
        !state.online -> "Нет связи"
        else -> warning?.second ?: cue?.reaction?.caption ?: "Всё спокойно"
    }
    return WidgetData(state.online, amber, daylight(), pet, headline,
        if (state.online && exchange != null) "Обмен · " + clockLabel(exchange.wall / 1000.0)
        else last?.let { "Обмен · $it" } ?: "Нет обмена",
        if (peers.isEmpty()) "—" else "${peers.count { it.online }} / ${peers.size}",
        tasks, unread, state.editionLabel(), charge("phone"), charge("tablet"),
        listOf("cpu", "ram", "disk").map { latest.percent(it) }, latest?.temperature(now),
        latest?.let { clockLabel(it.getDouble("observed")) },
        List(trend?.length() ?: 0) { trend?.optJSONObject(it).percent("cpu") },
        if (!state.online) Reaction.LOST else warning?.first ?: cue?.reaction)
}

internal object Widgets {
    private val work = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Mutex()
    private val queued = AtomicBoolean()
    private var previous: WidgetData? = null
    private var providers = emptyMap<Card, IntArray>()
    private var last: Long? = null
    private var scheduled = 0L
    @Volatile private var installed = false
    @Volatile var readsTasks = false
        private set

    // Coalesce wakeups. Read the current profile inside the lock, never queue old snapshots.
    fun changed(context: Context) {
        if (installed && queued.compareAndSet(false, true)) refresh(context, force = false)
    }

    fun refresh(context: Context, force: Boolean = true, finished: () -> Unit = {}) {
        val app = context.applicationContext
        work.launch {
            try {
                lock.withLock {
                    if (!force) queued.set(false)
                    if (!app.television) try {
                        update(app, force)
                    } catch (_: RuntimeException) {
                        // A missing launcher or deleted widget must never interrupt the connection.
                        previous = null
                    }
                }
            } finally { finished() }
        }
    }

    private fun update(context: Context, force: Boolean) {
        val manager = AppWidgetManager.getInstance(context)
        val prefs = context.prefs()
        if (force) providers = Card.entries.associateWith {
            manager.getAppWidgetIds(ComponentName(context, it.provider))
        }.filterValues { it.isNotEmpty() }
        val cards = providers
        installed = cards.isNotEmpty()
        readsTasks = Card.HOME in cards
        if (!installed || !prefs.contains("device")) last = null
        if (!installed) {
            previous = null
            expire(context, null)
            return
        }
        val state = live.value.takeIf { prefs.getBoolean("enabled", false) && prefs.contains("device") }
            ?: Live("Связь остановлена")
        val now = System.currentTimeMillis() / 1000.0
        if (state.online) last = state.exchange?.wall
        val data = widgetData(state, Inbox.state.value, prefs.getBoolean("amber", false),
            Residents.resolve(prefs.getString(PET_KEY, null)),
            if (context.resources.configuration.smallestScreenWidthDp >= 600) "tablet" else "phone",
            context.getSystemService(BatteryManager::class.java).getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY),
            last?.let { clockLabel(it / 1000.0) }, now, SystemClock.elapsedRealtime())
        expire(context, state.exchange?.takeIf { data.online })
        if (!force && data == previous) return
        for ((card, ids) in cards) {
            manager.updateAppWidget(ids, widgetView(context, card, data))
        }
        previous = data
    }

    // One non-waking fallback survives process death. It only rebuilds local RemoteViews.
    // Android may defer it. The launcher tracks elapsed age independently in the meantime.
    private fun expire(context: Context, time: ExchangeTime?) {
        val deadline = time?.elapsed?.plus(STALE_MS)
        if (deadline != null && scheduled > SystemClock.elapsedRealtime() && deadline - scheduled < 30_000) return
        if (deadline == null && scheduled == 0L) return
        val alarms = context.getSystemService(AlarmManager::class.java)
        val tick = PendingIntent.getBroadcast(context, 0,
            Intent(context, HouseWidget::class.java).setAction("dev.marvin.app.EXPIRE_WIDGETS"),
            PendingIntent.FLAG_IMMUTABLE)
        if (deadline == null) alarms.cancel(tick)
        else alarms.set(AlarmManager.ELAPSED_REALTIME, deadline, tick)
        scheduled = deadline ?: 0L
    }
}

internal fun widgetView(context: Context, card: Card, data: WidgetData): RemoteViews {
    val view = RemoteViews(context.packageName, card.layout)
    val accent = if (data.amber) 0xffffbf71.toInt() else 0xffa6d4ff.toInt()
    val dim = if (data.amber) 0xffd7c3ae.toInt() else 0xffb3c5d9.toInt()
    val warn = 0xffffb569.toInt()
    view.setInt(R.id.panel, "setBackgroundResource", if (data.amber) R.drawable.widget_covas else R.drawable.widget_marvin)
    fun text(id: Int, message: String, color: Int) {
        view.setTextViewText(id, message)
        view.setTextColor(id, color)
    }
    fun open(id: Int, action: String) {
        val intent = Intent(context, Home::class.java).setAction(action)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        view.setOnClickPendingIntent(id, PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_IMMUTABLE))
    }
    fun Int?.unit(suffix: String = "") = this?.let { "$it$suffix" } ?: "—"
    fun stats(labels: List<String>, values: List<String>) {
        listOf(R.id.key0, R.id.key1, R.id.key2).forEachIndexed { i, id -> text(id, labels[i], dim) }
        listOf(R.id.value0, R.id.value1, R.id.value2).forEachIndexed { i, id -> text(id, values[i], accent) }
    }
    open(R.id.panel, card.action)
    if (card == Card.HOME || card == Card.POWER) {
        view.setTextColor(R.id.age, dim)
        view.setChronometer(R.id.age, SystemClock.elapsedRealtime(), "Снимок · %s", true)
    }
    when (card) {
        Card.HOME -> {
            text(R.id.stamp, data.stamp, dim)
            text(R.id.event, data.headline, if (data.headline.contains('·') || !data.online) warn else accent)
            view.setImageViewBitmap(R.id.room, roomPicture(context, data, accent))
            stats(listOf("Были в сети", "В работе", "Непрочитано"),
                listOf(data.count, data.tasks.unit(), data.unread.unit()))
            open(R.id.slot1, WIDGET_TASKS)
            open(R.id.slot2, OPEN_REPLIES)
        }
        Card.BRIEF -> {
            text(R.id.stamp, data.briefing, dim)
            view.setImageViewBitmap(R.id.orb, dotPicture(accent))
        }
        Card.POWER -> {
            text(R.id.key0, "Телефон", dim)
            text(R.id.key1, "Планшет", dim)
            fun power(id: Int, bar: Int, charge: Int?) {
                val color = if (charge != null && charge <= 15) warn else accent
                text(id, charge.unit("%"), color)
                view.setImageViewBitmap(bar, powerPicture(charge, color))
            }
            power(R.id.value0, R.id.bar0, data.phone)
            power(R.id.value1, R.id.bar1, data.tablet)
        }
        Card.SERVER -> {
            text(R.id.heat, data.heat.unit(" °C"), if ((data.heat ?: 0) >= 90) warn else accent)
            stats(listOf("Процессор", "Память", "Диск"), data.metrics.map { it.unit("%") })
            view.setImageViewBitmap(R.id.chart, trendPicture(data.trend, accent))
            text(R.id.stamp, when {
                !data.online -> "Нет связи"
                data.measured == null -> "Нет свежих данных"
                data.trend.none { it != null } -> "Замер в " + data.measured
                else -> "Нагрузка CPU за 7 дней · " + data.measured
            }, dim)
        }
    }
    return view
}
