package dev.marvin.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.launch

@Composable
private fun Toggle(name: String, on: Boolean, change: (Boolean) -> Unit) {
    Switch(on, change, Modifier.semantics { contentDescription = name })
}

@Composable
internal fun Modules(generation: Int, filesOn: Boolean, openApps: () -> Unit, openControl: () -> Unit, changeFiles: (Boolean) -> Unit) {
    val context = LocalContext.current
    val prefs = context.prefs()
    val scheme = MaterialTheme.colorScheme
    var system by remember { mutableStateOf(prefs.getBoolean(SYSTEM, true)) }
    var builtIn by remember { mutableStateOf("") }
    var chosen by remember(generation) { mutableStateOf<Extension?>(null) }
    var refresh by remember { mutableIntStateOf(0) }
    var installed by remember { mutableStateOf<List<Extension>?>(null) }
    var error by remember { mutableStateOf(false) }
    LaunchedEffect(generation, refresh) {
        installed = withContext(Dispatchers.IO) { runCatching { context.extensions() }.getOrNull() }
        error = installed == null
    }
    val enabled = remember(installed, refresh, generation) {
        installed.orEmpty().filter { it.enabled(prefs) }
    }
    fun systemSwitch(value: Boolean) {
        system = value
        prefs.edit().putBoolean(SYSTEM, value).apply()
    }
    fun authorize(module: Extension, value: Boolean) {
        val edit = prefs.edit()
        if (value) edit.putString(module.key, module.identity) else edit.remove(module.key)
        edit.apply()
        chosen = null
        refresh++
    }
    Text("Встроенные", style = MaterialTheme.typography.titleMedium, color = scheme.primary)
    Rule()
    Tile(R.drawable.ic_cpu, "Система", "Заряд, память и сеть", onOpen = { builtIn = SYSTEM }) {
        Toggle("Доступ к системе", system, ::systemSwitch)
    }
    Tile(R.drawable.ic_arrows_left_right, "Передача файлов", "Отправка и приём", onOpen = { builtIn = FILES }) {
        Toggle("Обмен файлами", filesOn, changeFiles)
    }
    val connection by live.collectAsState()
    val replies by Inbox.state.collectAsState()
    if (replies.scope.isNotEmpty() && replies.scope == connection.inboxKey) {
        val scope = rememberCoroutineScope()
        Tile(R.drawable.ic_replies, "Ответы ChatGPT", "История на этом устройстве", onOpen = { builtIn = "inbox" }) {
            Toggle("Приём ответов", replies.enabled) { value ->
                scope.launch(Dispatchers.IO) { Inbox.configure(context, replies.scope, enabled = value) }
            }
        }
    }
    Tile(R.drawable.ic_apps, "Приложения", "Список и время использования", onOpen = openApps) {
        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(24.dp), tint = scheme.primary)
    }
    val controls by Controls.state.collectAsState()
    Tile(R.drawable.ic_control, "Управление", if (controls.enabled) "Запросы ChatGPT" else "Выключено", onOpen = openControl) {
        Icon(painterResource(R.drawable.ic_caret_right), null, Modifier.size(24.dp), tint = scheme.primary)
    }
    Spacer(Modifier.height(15.dp))
    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        Text("Расширения", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, color = scheme.primary)
        TextButton(onClick = { refresh++ }) { Text("Обновить") }
    }
    Rule()
    if (error) Text("Не удалось проверить приложения. Повторите поиск.", color = scheme.error)
    else if (installed == null) LinearProgressIndicator(Modifier.fillMaxWidth())
    installed.orEmpty().forEach { module ->
        val active = module in enabled
        val updated = !active && prefs.contains(module.key)
        Tile(R.drawable.ic_cube, module.title, when {
            updated -> "Проверьте новую версию"
            active -> "Подключено · MCP"
            else -> "Не подключено"
        }, onOpen = { chosen = module }) {
            Toggle("Расширение " + module.title, active) {
                if (active) authorize(module, false) else chosen = module
            }
        }
    }
    Text("Установите APK расширения из доверенного источника и вернитесь сюда. " +
        "Проверьте список инструментов перед подключением.", Modifier.padding(vertical = 14.dp),
        color = scheme.onSurfaceVariant)
    if (builtIn.isNotEmpty()) {
        val isSystem = builtIn == SYSTEM
        AlertDialog(onDismissRequest = { builtIn = "" },
            title = { Text(if (isSystem) "Система" else if (builtIn == FILES) "Передача файлов" else "Ответы ChatGPT") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    if (isSystem) {
                        Text(if (system) "Сервер может читать" else "Чтение отключено", color = scheme.primary)
                        listOf(R.drawable.ic_device_mobile to "Об устройстве", R.drawable.ic_lightning to "Заряд и температура",
                            R.drawable.ic_memory to "Оперативная память", R.drawable.ic_database to "Хранилище",
                            R.drawable.ic_wifi to "Сеть").forEach { (icon, label) ->
                            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                Icon(painterResource(icon), null, Modifier.size(22.dp), tint = scheme.primary)
                                Text(label)
                            }
                        }
                        Text("Состояние подключения и список доступных инструментов остаются в ядре.")
                    } else if (builtIn == "inbox") {
                        Text("Через Marvin Server можно отправлять ответы на это устройство и узнавать, открывали ли их. Переписка ChatGPT сюда не копируется.")
                        Text("Срок хранения меняется во вкладке «Ответы». При смене профиля история удаляется.")
                    } else {
                        Text("Файл отправляется после согласия получателя. Обоим устройствам нужна связь с сервером.")
                        Text("Отключение остановит текущую передачу. Сохранённые файлы останутся в «Загрузках».")
                    }
                }
            },
            confirmButton = { TextButton(onClick = { builtIn = "" }) { Text("Понятно") } })
    }
    chosen?.let { module ->
        val active = module in enabled
        val conflict = !active && enabled.any { it.id == module.id }
        AlertDialog(onDismissRequest = { chosen = null },
            title = { Text(module.title) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("Отдельное приложение · версия " + module.version)
                    Text(module.component.packageName, color = scheme.primary)
                    Text("Сервер сможет запрашивать данные у этого приложения через MCP. Подключайте только знакомые расширения.")
                    module.tools.forEach { Text(module.fullName(it), style = MaterialTheme.typography.bodyMedium) }
                    Text("Подпись SHA-256\n" + module.signer.chunked(8).joinToString(" "),
                        style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
                    if (conflict) Text("Отключите другой модуль с тем же идентификатором.", color = scheme.error)
                    if (!active && enabled.size >= 32) Text("Уже подключено 32 расширения.", color = scheme.error)
                }
            },
            confirmButton = {
                Button(enabled = active || (!conflict && enabled.size < 32),
                    onClick = { authorize(module, !active) }) { Text(if (active) "Отключить" else "Подключить") }
            },
            dismissButton = { TextButton(onClick = { chosen = null }) { Text("Отмена") } })
    }
}
