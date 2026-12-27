package dev.marvin.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Composable
import androidx.compose.foundation.background
import androidx.compose.ui.graphics.Color
import org.json.JSONArray

/** Shell-only test host. No connection, invitations, commands or production data. */
class DisplayLab : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent.hasExtra("publish")) {
            val state = if (intent.getBooleanExtra("publish", false))
                Live("Тест", listOf(Peer("Phone", "Test", true, true, "lab", false, "phone", null)),
                    online = true, exchange = ExchangeTime())
            else Live("Нет связи")
            val view = widgetView(this, Card.HOME, widgetData(state, InboxState(), false, Residents.resolve("koda"),
                "phone", 81, null, System.currentTimeMillis() / 1000.0, android.os.SystemClock.elapsedRealtime()))
            startActivity(android.content.Intent(this, WidgetHostLab::class.java).putExtra("widget", view)
                .addFlags(android.content.Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
            finish()
            return
        }
        val data = obj("fresh" to true, "latest" to obj("observed" to 1782805700, "cpu" to 18,
            "ram" to 46, "disk" to 68, "cpu_c" to 51), "trend" to JSONArray().apply {
            repeat(28) { put(obj("cpu" to (10 + 13 * it % 65))) }
        })
        val state = Live("Сервер на связи", listOf(
            Peer("Личный телефон", "Общее", true, false, "phone", false, "phone", null, data),
            Peer("Телевизор", "Общее", true, true, "screen", false, "tv", null,
                obj("fresh" to true, "latest" to obj("observed" to 1782805700, "ram" to 37, "disk" to 24)),
                shared = true)
        ), true, serverMetrics = data)
        setContent {
            val amber = intent.getBooleanExtra("amber", false)
            MarvinTheme(amber) {
                Surface(Modifier.fillMaxSize()) {
                    Box(Modifier.safeDrawingPadding()) {
                        val resident = Residents.resolve(intent.getStringExtra("resident"))
                        if (intent.getBooleanExtra("widgets", false)) WidgetLab(amber, resident)
                        else CompositionLocalProvider(LocalPet provides resident) {
                            TelevisionHome(amber, state) { Text("Проверка настроек") }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun WidgetLab(amber: Boolean, resident: Resident) {
    val data = WidgetData(true, amber, if (amber) Daylight.EVENING else Daylight.DAWN, resident,
        if (amber) "Планшет · 12%" else "На связи", "Обмен · 08:50", "4 / 5", 2, 3,
        "08:45 · 8 карточек", 82, if (amber) 12 else 36, listOf(18, 46, 68), 51, "08:48",
        listOf(14, 17, 43, 19, 18, 24, 43, 52, 29, 25, 37, 59, 46, 18, 27, 42, 18, 29, 34, 41, 23, 37, 61, 72, 48, 31, 24, 18))
    @Composable fun preview(card: Card, modifier: Modifier) {
        AndroidView(factory = { context ->
            val parent = android.widget.FrameLayout(context)
            parent.addView(widgetView(context, card, data).apply(context, parent))
            // A live Chronometer prevents uiautomator dump from reaching its idle window.
            parent.post {
                val id = when (card) {
                    Card.BRIEF -> R.id.title
                    Card.POWER -> R.id.key1
                    else -> return@post
                }
                val text = parent.findViewById<android.widget.TextView>(id)
                check(text.isShown && text.width > 0)
                android.util.Log.i("MarvinWidgetLab", "preview $amber " + text.text)
            }
            parent
        }, modifier = modifier)
    }
    Column(Modifier.fillMaxSize().background(Color(0xff292838)).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)) {
        preview(Card.HOME, Modifier.fillMaxWidth().weight(1f))
        Row(Modifier.fillMaxWidth().weight(1f), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            preview(Card.BRIEF, Modifier.weight(1f).fillMaxHeight())
            preview(Card.POWER, Modifier.weight(1f).fillMaxHeight())
        }
        preview(Card.SERVER, Modifier.fillMaxWidth().weight(1f))
    }
}
