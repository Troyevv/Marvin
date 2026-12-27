package dev.marvin.app

import android.app.Activity
import android.app.NotificationManager
import android.content.Intent
import android.provider.Settings
import android.view.WindowManager
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogWindowProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
internal fun PhonePanel(state: Live, requested: String?, opened: () -> Unit) {
    val context = LocalContext.current
    if (context.prefs().getString("kind",null) != "phone") return
    val feed by PhoneAccess.feed.collectAsState()
    val scope = rememberCoroutineScope()
    var note by remember { mutableStateOf("") }
    var creating by remember { mutableStateOf(false) }
    var trust by remember { mutableStateOf(false) }
    var selected by remember { mutableStateOf<String?>(null) }
    var session by remember { mutableStateOf(false) }
    var now by remember { mutableLongStateOf(System.currentTimeMillis()/1000) }
    LaunchedEffect(Unit) { while (true) { delay(1000); now = System.currentTimeMillis()/1000 } }
    LaunchedEffect(requested, feed.cards) {
        if (!requested.isNullOrBlank() && feed.supported) {
            val card = feed.cards.find { it.operation == requested }
            selected = card?.ticket
            session = false
            note = if (card == null) "Запрос уже закрыт или истёк" else ""
            opened()
        }
    }
    val c = MaterialTheme.colorScheme
    val active = feed.waiting.isEmpty() && state.online
    Column(Modifier.fillMaxWidth().padding(bottom = 22.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Heading("Доступ")
            Spacer(Modifier.weight(1f))
            if (feed.code.isNotEmpty()) TextButton(onClick = { trust = !trust }) {
                Text(if (trust) "Скрыть" else "Доверие")
            }
        }
        when {
            !state.online -> Text("Нет связи с сервером",color=c.onSurfaceVariant)
            !feed.supported -> Text("Нужны личный профиль и Marvin Server 0.1.10 или новее.",color=c.onSurfaceVariant)
            feed.code.isEmpty() -> {
                Text("Получайте запросы с ПК и сервера. Для подтверждения нужен отпечаток или код блокировки телефона.",color=c.onSurfaceVariant)
                FilledTonalButton(enabled = !creating, onClick = {
                    creating = true
                    scope.launch {
                        val ok = withContext(Dispatchers.IO) { runCatching { PhoneAccess.enable(context) }.isSuccess }
                        note = if (ok) "Ждём ответ сервера…" else "Проверьте блокировку экрана и настройте биометрию."
                        if (!ok) creating = false
                    }
                }) { Text("Настроить подтверждения") }
            }
            else -> {
                LaunchedEffect(feed.code) { if (creating) { note = ""; trust = true; creating = false } }
                if (trust || feed.cards.isEmpty()) {
                    Text("Код телефона · " + feed.code, color=c.primary, fontFamily=FontFamily.Monospace)
                    Text("Сверьте код в настройках подключения на ПК или на странице владельца сервера. Выберите «Доверять телефону». Там же можно отозвать доверие.", color=c.onSurfaceVariant)
                }
                val nm = context.getSystemService(NotificationManager::class.java)
                if (!nm.areNotificationsEnabled() || nm.getNotificationChannel("approve")?.importance == NotificationManager.IMPORTANCE_NONE)
                    TextButton(onClick = { context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                        .putExtra(Settings.EXTRA_APP_PACKAGE,context.packageName)) }) { Text("Включить уведомления") }
                for (card in feed.cards) {
                    val left = (card.until-now).coerceAtLeast(0)
                    val pending = card.operation.isNotEmpty()
                    Column(Modifier.fillMaxWidth().background(c.surfaceContainer, RoundedCornerShape(22.dp)).padding(18.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(14.dp)) {
                            Icon(painterResource(if (card.server) R.drawable.ic_hard_drives else R.drawable.ic_desktop),
                                null,Modifier.size(30.dp),tint=c.primary)
                            Column {
                                Heading(card.name)
                                Text(when {
                                    pending -> "Нужно подтверждение"
                                    left > 0 -> (if (card.root) "Root" else "Сессия") + " · ещё " + ((left+59)/60) + " мин"
                                    card.permanent -> "Обычные команды разрешены"
                                    else -> "В сети"
                                }, color=if (pending) c.primary else c.onSurfaceVariant)
                            }
                        }
                        if (pending) Button({ session = false; selected = card.ticket }, Modifier.fillMaxWidth(),enabled=active) {
                            Text("Проверить команду")
                        }
                        if (card.choices.has("stop")) OutlinedButton({
                            PhoneAccess.approve(context as Activity,card,"stop") { note=it }
                        },Modifier.fillMaxWidth(),enabled=active) { Text(if (card.permanent) "Остановить root" else "Остановить доступ") }
                        if (!pending && (card.choices.has("open") || card.choices.has("root"))) FilledTonalButton({
                            session = true
                            selected = card.ticket
                        },Modifier.fillMaxWidth(),enabled=active) { Text(if (!card.choices.has("open")) "Разрешить root на 2 часа" else "Разрешить на 2 часа") }
                    }
                }
            }
        }
        val text = when {
            feed.waiting.isNotEmpty() -> "Ждём подтверждение устройства…"
            note.isNotEmpty() -> note
            else -> feed.result
        }
        if (text.isNotEmpty()) Text(text, color=c.primary)
    }
    val card = feed.cards.find { it.ticket == selected }
    if (selected != null && (card == null || !state.online || card.expires <= now)) {
        LaunchedEffect(selected) { selected = null; note = "Запрос изменился. Проверьте текущее состояние." }
    } else if (card != null) {
        Dialog(onDismissRequest = { selected = null }) {
            val parent = LocalView.current.parent as? DialogWindowProvider
            DisposableEffect(parent) {
                parent?.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                onDispose { }
            }
            var root by remember(card.ticket) { mutableStateOf(!card.choices.has("open") && card.server) }
            val sign: (String) -> Unit = { choice ->
                PhoneAccess.approve(context as Activity,card,choice) { note = it; selected = null }
            }
            Surface(shape=RoundedCornerShape(24.dp),color=c.surfaceContainer) {
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(20.dp),
                    verticalArrangement=Arrangement.spacedBy(14.dp)) {
                    Text(card.name + if (card.server) " · Linux" else " · Windows", color=c.primary)
                    Heading(if (session) "Доступ на 2 часа" else if (card.server) "Разрешить скрипт root?" else "Разрешить команду?",true)
                    card.command?.let { cmd ->
                        Text("Осталось " + (card.body.getLong("deadline")-now).coerceAtLeast(0) + " с", color=c.onSurfaceVariant)
                        if (!card.server && cmd.optBoolean("elevated")) {
                            Text("Администратор Windows",color=c.error)
                            Text("Разовое разрешение. Windows применит настройки UAC этого компьютера. Повышение прав может пройти без дополнительного запроса.")
                        }
                        Text(if (card.server) "/bin/sh" else cmd.getString("shell"))
                        Text(cmd.getString(if (card.server) "script" else "command"),Modifier.fillMaxWidth()
                            .background(c.surface, RoundedCornerShape(12.dp)).padding(12.dp),fontFamily=FontFamily.Monospace)
                        Text("Папка · " + cmd.getString("cwd") + "\nВремя · " + cmd.getInt(if (card.server) "timeout_seconds" else "timeout") + " с")
                        cmd.optJSONArray("args")?.let { args ->
                            for (i in 0 until args.length()) Text("Аргумент ${i+1} · " + args.getString(i))
                        }
                        cmd.optJSONObject("guard")?.let { guard ->
                            Text("Защита доступа · " + guard.getString("target"))
                            for ((k,v) in listOf("precheck" to "До запуска","verify" to "Проверка","rollback" to "Откат","verify_rollback" to "Проверка отката")) {
                                Text(v,color=c.primary)
                                Text(guard.getString(k), fontFamily=FontFamily.Monospace)
                            }
                        }
                    }
                    if (session) {
                        if (card.server && card.choices.has("root")) {
                            Row(verticalAlignment=Alignment.CenterVertically) {
                                Text("Полный доступ root",Modifier.weight(1f))
                                Switch(root,{ root=it },enabled=card.choices.has("open"))
                            }
                        }
                        Text("Любой чат с правом команд через Marvin Server сможет выполнять их без отдельных подтверждений. Остановить сессию можно в разделе «Доступ».")
                        Button({ sign(if (root) "root" else "open") },Modifier.fillMaxWidth()) {
                            Text(if (root) "Разрешить с root на 2 часа" else "Разрешить на 2 часа")
                        }
                        TextButton({ selected=null },Modifier.fillMaxWidth()) { Text("Отмена") }
                    } else {
                        Text("Запрос через Marvin Server. Проверьте команду и папку перед подтверждением.",color=c.onSurfaceVariant)
                        Button({ sign("once") },Modifier.fillMaxWidth()) { Text("Разрешить один раз") }
                        if (card.choices.has("open") || card.choices.has("root")) FilledTonalButton({ session=true },Modifier.fillMaxWidth()) {
                            Text("Разрешить на 2 часа")
                        }
                        TextButton({ sign("deny") },Modifier.fillMaxWidth()) { Text("Отклонить",color=c.error) }
                    }
                }
            }
        }
    }
}
