package dev.marvin.lab

import android.app.Activity
import android.app.KeyguardManager
import android.content.pm.PackageManager
import android.content.Intent
import android.graphics.Color
import android.graphics.Rect
import android.graphics.Typeface
import android.os.*
import android.view.View
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

/** Disposable first-party test screen. No access to LabActivity, pairing fields or system UI. */
class Podcasts : Activity() {
    private val host = "dev.marvin.app.debug"
    private var uid = -1
    private var owner: Messenger? = null
    private var until = 0L
    private lateinit var column: LinearLayout
    private val rows = mutableListOf<TextView>()
    private val accent = Color.rgb(131, 215, 246)
    private val handler = Handler(Looper.getMainLooper())
    private var screen = ""
    private var browse = false
    private var steps = 0
    private lateinit var progress: TextView
    private var detail: String? = null
    private var topic: String? = null
    private lateinit var query: EditText
    private lateinit var submit: Button
    private var searched = false
    private lateinit var scroller: ScrollView
    private lateinit var feed: LinearLayout
    private val episodes = listOf("Марс · Следы воды", "Луна · Обратная сторона", "Марс · Посадка ровера",
        "Марс · Пылевые бури", "Юпитер · Спутники", "Венера · Атмосфера")
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        if (state != null || callingPackage != host ||
            packageManager.checkSignatures(host, packageName) != PackageManager.SIGNATURE_MATCH) return finish()
        uid = packageManager.getPackageUid(host, 0)
        owner = intent.getParcelableExtra("owner", Messenger::class.java) ?: return finish()
        column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(54), dp(24), dp(36))
        }
        setContentView(ScrollView(this).apply {
            setBackgroundColor(Color.rgb(13, 21, 33))
            addView(column)
        })
        title()
        line("Доступ к названиям", 25)
        line("Все чаты через Marvin Server увидят названия учебных выпусков. Доступ до 5 минут или до выхода.", 17)
        button("Показать названия") { begin() }
        button("Отказаться") { stop() }
        line("Открыть, листать, выйти · до 10 действий.", 16)
        button("Разрешить просмотр выпусков") { browse = true; begin() }
        line("Поиск добавит ввод только выбранной темы и нажатие «Найти».", 16)
        val topics = episodes.map { it.substringBefore(" ·") }.distinct()
        val choice = Spinner(this).apply {
            adapter = ArrayAdapter(this@Podcasts, android.R.layout.simple_spinner_dropdown_item, topics)
        }
        column.addView(choice)
        button("Разрешить поиск по теме") {
            topic = choice.selectedItem as String
            browse = true
            begin()
        }
    }

    private fun title() {
        line("MARVIN  /  LAB     •     ПОДКАСТЫ", 14).apply {
            setTextColor(accent)
            typeface = Typeface.DEFAULT_BOLD
        }
    }

    private fun line(value: String, size: Int) = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(Color.WHITE)
        setPadding(0, dp(8), 0, dp(12))
        column.addView(this)
    }

    private fun button(label: String, run: () -> Unit) {
        column.addView(Button(this).apply {
            text = label
            isAllCaps = false
            setOnClickListener { run() }
        })
    }

    private fun begin() {
        if (until != 0L || !hasWindowFocus() || isInMultiWindowMode) return
        until = SystemClock.elapsedRealtime() + 300000
        screen = UUID.randomUUID().toString()
        column.removeAllViews()
        title()
        progress = line("Доступ открыт · до 5 минут", 18).apply { setTextColor(accent) }
        if (browse) progress.text = "До 5 минут · осталось действий 10"
        button("Остановить") { stop() }
        topic?.let { term ->
            line("Выбрано · $term", 18)
            query = EditText(this).apply {
                hint = "Тема выпуска"
                isFocusable = false
                isLongClickable = false
                isSaveEnabled = false
                importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
                column.addView(this)
            }
            submit = Button(this).apply {
                text = "Найти"
                isEnabled = false
                setOnClickListener {
                    if (query.text.toString() == term) {
                        searched = true
                        isEnabled = false
                        render()
                    }
                }
                column.addView(this)
            }
        }
        line("Учебные выпуски", 24)
        feed = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        scroller = ScrollView(this).apply {
            addView(feed)
            setOnScrollChangeListener { _, _, _, _, _ -> refresh() }
        }
        column.addView(scroller, -1, dp(192))
        render()
        handler.postDelayed({ stop() }, 300000)
        val reply = Messenger(Handler(mainLooper) { request ->
            if (request.sendingUid == uid) {
                if (request.what == 0) stop() else respond(request)
            }
            true
        })
        runCatching { owner!!.send(Message.obtain(null, 1).apply { replyTo = reply; arg1 = if (browse) 1 else 0 }) }.onFailure { stop() }
    }

    private fun refresh() { screen = UUID.randomUUID().toString() }

    private fun render() {
        refresh()
        scroller.scrollTo(0, 0)
        rows.clear()
        feed.removeAllViews()
        val listing = detail == null
        val titles = detail?.let { listOf(it) } ?: if (searched)
            episodes.filter { it.substringBefore(" ·") == topic } else episodes
        titles.forEach { label ->
            val row = TextView(this).apply {
                text = label
                textSize = 18f
                setTextColor(if (listing && browse && (topic == null || searched)) accent else Color.WHITE)
                gravity = android.view.Gravity.CENTER_VERTICAL
                if (listing && browse && (topic == null || searched)) setOnClickListener { detail = label; render() }
            }
            rows.add(row)
            feed.addView(row, -1, dp(64))
        }
        if (!listing) feed.addView(Button(this).apply {
            text = "К выпускам"
            setOnClickListener { detail = null; render() }
        })
    }

    private fun View.visible(): Boolean {
        val rect = Rect()
        return isShown && width > 0 && height > 0 && getLocalVisibleRect(rect) &&
            rect.height() == height && rect.width() == width
    }

    private fun step(args: JSONObject): String {
        if (!browse || steps >= 10) return "access_ended"
        if (screen != args.optString("screen_id") || feed.isLayoutRequested) return "stale_screen"
        val element = args.optString("element_id")
        if (topic != null && !searched && args.optString("action") !in setOf("back", "home")) {
            if (args.optString("action") == "set_text" && element == "search" && query.visible() &&
                !submit.isEnabled && args.opt("text") == topic) {
                query.setText(topic)
                submit.isEnabled = true
            } else if (args.optString("action") == "tap" && element == "submit" && submit.visible() && submit.isEnabled) {
                if (!submit.performClick() || !searched) return "result_unknown"
            } else return "outside_plan"
        } else when (args.optString("action")) {
            "tap" -> {
                val index = rows.indices.singleOrNull { element == "row-$it" } ?: return "unknown_element"
                val row = rows[index]
                if (!row.visible() || !row.isClickable || !row.performClick()) return "element_unavailable"
            }
            "scroll_up", "scroll_down" -> {
                val direction = if (args.getString("action") == "scroll_up") -1 else 1
                if (element != "list" || !scroller.visible() || !scroller.canScrollVertically(direction))
                    return "element_unavailable"
                scroller.scrollBy(0, scroller.height * direction)
            }
            "back" -> {
                if (detail == null) return "leaving"
                detail = null
                render()
            }
            "home" -> return "leaving"
            else -> return "unsupported"
        }
        steps++
        progress.text = if (steps == 10) "Лимит исчерпан · только чтение" else "До 5 минут · осталось действий " + (10 - steps)
        refresh()
        return "applied"
    }

    private fun respond(request: Message) {
        if (!hasWindowFocus() || isFinishing || isDestroyed || isInMultiWindowMode ||
            SystemClock.elapsedRealtime() >= minOf(until, request.data.getLong("expires")) ||
            owner?.binder?.isBinderAlive != true || getSystemService(KeyguardManager::class.java).isKeyguardLocked) {
            stop()
            return
        }
        val value = JSONObject().put("package_name", packageName).put("active", true)
        if (request.what == 3) {
            val items = JSONArray()
            rows.forEachIndexed { index, row ->
                if (row.visible()) {
                    items.put(JSONObject().put("element_id", "row-$index").put("role", "title").put("text", row.text)
                        .put("can_tap", row.isClickable && steps < 10))
                }
            }
            if (topic != null && !searched && query.visible() && submit.visible()) {
                items.put(JSONObject().put("element_id", "search").put("role", "search").put("allowed_text", topic)
                    .put("can_set_text", !submit.isEnabled))
                items.put(JSONObject().put("element_id", "submit").put("role", "button").put("text", submit.text)
                    .put("can_tap", submit.isEnabled))
            }
            if (browse && steps < 10 && (topic == null || searched) && scroller.visible() && detail == null)
                items.put(JSONObject().put("element_id", "list").put("role", "list")
                    .put("scroll_up", scroller.canScrollVertically(-1)).put("scroll_down", scroller.canScrollVertically(1)))
            value.put("screen_id", screen).put("elements", items).put("remaining_steps", if (browse) 10 - steps else 0)
        }
        val action = request.data.getString("step")?.let { JSONObject(it) }
        if (request.what == 4 && action != null) {
            value.put("reason", step(action))
        }
        runCatching {
            request.replyTo.send(Message.obtain(null, request.what).apply {
                data = Bundle().apply { putString("result", value.toString()) }
            })
        }.onFailure { stop() }
        if (value.optString("reason") == "leaving") {
            if (action?.getString("action") == "home") {
                runCatching { startActivity(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)) }
            }
            stop()
        }
    }

    private fun stop() {
        until = 0
        handler.removeCallbacksAndMessages(null)
        runCatching { owner?.send(Message.obtain(null, 0)) }
        owner = null
        finish()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus && until != 0L) stop()
    }

    override fun onPause() {
        if (owner != null) stop()
        super.onPause()
    }
}
