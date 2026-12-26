package dev.marvin.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import org.json.JSONArray

/** Non-exported test host. No connection, invitations, commands or production data. */
class DisplayLab : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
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
                        TelevisionHome(amber, state) { Text("Проверка настроек") }
                    }
                }
            }
        }
    }
}
