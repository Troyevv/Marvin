package dev.marvin.lab

import android.app.Activity
import android.app.KeyguardManager
import android.content.pm.PackageManager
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
        line("Все чаты через Marvin Server смогут прочитать видимые названия учебных выпусков. Доступ закроется через пять минут или при выходе.", 17)
        button("Показать названия") { begin() }
        button("Отказаться") { stop() }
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
        line("Доступ открыт · до 5 минут", 18).setTextColor(accent)
        button("Остановить") { stop() }
        line("Учебные выпуски", 24)
        listOf("Марс · Следы воды", "Луна · Обратная сторона", "Марс · Посадка ровера").forEach {
            rows.add(line(it, 18))
        }
        handler.postDelayed({ stop() }, 300000)
        val reply = Messenger(Handler(mainLooper) { request ->
            if (request.sendingUid == uid) {
                if (request.what == 0) stop() else respond(request)
            }
            true
        })
        runCatching { owner!!.send(Message.obtain(null, 1).apply { replyTo = reply }) }.onFailure { stop() }
    }

    private fun respond(request: Message) {
        if (!hasWindowFocus() || isFinishing || isDestroyed || isInMultiWindowMode ||
            SystemClock.elapsedRealtime() >= until || getSystemService(KeyguardManager::class.java).isKeyguardLocked) {
            stop()
            return
        }
        val value = JSONObject().put("package_name", packageName).put("active", true)
        if (request.what == 3) {
            val items = JSONArray()
            rows.forEachIndexed { index, row ->
                val rect = Rect()
                if (row.isShown && row.getLocalVisibleRect(rect) && rect.height() == row.height) {
                    items.put(JSONObject().put("element_id", "row-$index").put("role", "title").put("text", row.text))
                }
            }
            value.put("screen_id", screen).put("elements", items)
        }
        runCatching {
            request.replyTo.send(Message.obtain(null, request.what).apply {
                data = Bundle().apply { putString("result", value.toString()) }
            })
        }.onFailure { stop() }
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
