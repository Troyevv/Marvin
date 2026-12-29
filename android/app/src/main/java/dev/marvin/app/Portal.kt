package dev.marvin.app

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicReference

private const val LABEL = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
private val address = Regex("$LABEL[.]$LABEL[.]ts[.]net")
internal fun validFunnel(host: String) = address.matches(host)

internal class PortalAccess(private val host: String) {
    init { require(validFunnel(host)) }
    class Login(val id: String, val link: CompletableDeferred<String>)
    val pending = AtomicReference<Login?>()

    suspend fun open(): String? {
        val login = Login(id(), CompletableDeferred())
        if (!pending.compareAndSet(null, login)) return null
        return try {
            withTimeoutOrNull(12000) { login.link.await() }
        } finally {
            pending.compareAndSet(login, null)
        }
    }

    fun receive(login: Login, reply: JSONObject?) {
        if (reply == null || reply.optString("request") != login.id) return
        val ticket = reply.optString("ticket")
        if (ticket.matches(Regex("[a-f0-9]{64}")) && pending.compareAndSet(login, null))
            login.link.complete("https://$host:8443/start#$ticket")
    }
}

@Composable
internal fun PortalButton(state: Live) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val colors = MaterialTheme.colorScheme
    val access = state.portal
    var busy by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf("") }
    fun browse(url: String) {
        problem = ""
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
        } catch (_: ActivityNotFoundException) {
            problem = "Установите браузер, чтобы открыть портал."
        } catch (_: SecurityException) {
            problem = "Android не разрешил открыть браузер."
        }
    }
    Column {
        FilledTonalButton(
            enabled = !busy && (access != null || !state.away),
            modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(18.dp),
            colors = ButtonDefaults.filledTonalButtonColors(containerColor = colors.primary.copy(.11f),
                contentColor = colors.primary),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 13.dp),
            onClick = {
                if (access == null) browse("http://marvin.local/")
                else scope.launch {
                    busy = true
                    problem = ""
                    try {
                        val url = access.open()
                        if (url != null && live.value.portal === access) browse(url)
                        else problem = "Не удалось открыть портал. Проверьте связь с сервером."
                    } finally { busy = false }
                }
            }
        ) {
            Surface(shape = CircleShape, color = colors.primary.copy(.13f)) {
                Icon(painterResource(R.drawable.ic_house), null, Modifier.padding(10.dp).size(23.dp), tint = colors.primary)
            }
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f), horizontalAlignment = Alignment.Start) {
                Text("Портал Marvin", fontFamily = brand, style = MaterialTheme.typography.titleMedium)
                Text(when {
                    busy -> "Открываем портал…"
                    access != null -> "Открыть в браузере"
                    state.away -> "Доступен дома"
                    else -> "marvin.local · Домашняя сеть"
                }, color = colors.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            }
            if (busy) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            else Text("↗", style = MaterialTheme.typography.headlineSmall)
        }
        if (!state.away && access != null) TextButton(onClick = { browse("http://marvin.local/") }) {
            Text("Домашний адрес · marvin.local")
        }
        if (problem.isNotEmpty()) Text(problem, color = colors.error)
    }
}
